"""The workflows Audrey can complete, as typed drafts.

Each workflow is four small pieces:
  model      the fixed fields the agent may fill (Pydantic)
  facts      what the gateway looks up in the plant before deciding
  read_back  what is said back to the worker before anything is saved
  commit     the writes, done only by the gateway after checks and approvals

Adding a workflow means adding one entry here and its rules in config/policy.yaml.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Callable, Literal

from pydantic import BaseModel, Field

from .plant import Plant, norm


class Unresolved(Exception):
    """A spoken reference (machine, space) that matches nothing in the plant."""


def spell(value: object) -> str:
    """'7719' -> '7 7 1 9', so digits survive line noise in a read-back."""
    return " ".join(str(value))


def names(items: list[str]) -> str:
    return ", ".join(items) if items else "none"


def hhmm(ts: datetime) -> str:
    return ts.strftime("%H:%M")


@dataclass
class Tx:
    """Write handle given to a commit function. Collects receipts and notices."""

    plant: Plant
    entry_id: str
    speaker: str
    approver: str | None = None
    now: datetime = field(default_factory=datetime.now)
    receipts: list[dict] = field(default_factory=list)
    notices: list[tuple[str, str]] = field(default_factory=list)  # (role, message)

    def write(self, table: str, key: str, record: dict | None, action: str) -> None:
        self.receipts.append(self.plant.write(table, key, record, entry_id=self.entry_id, action=action))

    def patch(self, table: str, key: str, changes: dict, action: str) -> None:
        self.receipts.append(self.plant.patch(table, key, changes, entry_id=self.entry_id, action=action))

    def notify(self, role: str, message: str) -> None:
        self.notices.append((role, message))

    def name(self, person_id: str | None) -> str:
        return self.plant.people.get(person_id or "", {}).get("name", person_id or "someone")


@dataclass
class Workflow:
    kind: str
    model: type[BaseModel]
    description: str
    facts: Callable[[BaseModel, Plant, str, datetime], dict]
    read_back: Callable[[BaseModel, dict], str]
    commit: Callable[[BaseModel, dict, Tx], str]
    hold: Callable[[BaseModel, dict, Tx], None] | None = None  # writes made when a rule refuses with on_block: hold


WORKFLOWS: dict[str, Workflow] = {}


def register(kind: str, model: type[BaseModel], description: str):
    def wrap(cls):
        WORKFLOWS[kind] = Workflow(kind, model, description, cls.facts, cls.read_back, cls.commit, getattr(cls, "hold", None))
        return cls

    return wrap


def _machine(plant: Plant, spoken: str) -> tuple[str, dict]:
    mid = plant.resolve_machine(spoken)
    if not mid:
        raise Unresolved(f"I don't know a machine called '{spoken}'. Which machine?")
    return mid, plant.get("machines", mid)


def _lock_facts(plant: Plant, spoken_machine: str) -> dict:
    mid, m = _machine(plant, spoken_machine)
    required = m.get("lockout_list", [])
    permit = plant.open_lockout_permit(mid)
    locked = list(permit["locks"]) if permit else []
    by_id = {p["id"]: p["name"] for p in required}
    missing = [p["id"] for p in required if p["id"] not in locked]
    return {
        "machine_id": mid,
        "machine": m["name"],
        "permit_open": permit is not None,
        "permit_id": permit["id"] if permit else "",
        "required": [p["id"] for p in required],
        "required_names": names([p["name"] for p in required]),
        "locks_on": locked,
        "locks_on_names": names([by_id.get(i, i) for i in locked]),
        "missing": missing,
        "missing_names": names([by_id[i] for i in missing]),
    }


# =============================================================== A · Lockout


class MachineOnly(BaseModel):
    machine: str = Field(description="Machine as spoken, e.g. 'Machine 4' or 'M4'.")


class CreateWorkOrder(BaseModel):
    machine: str = Field(description="Machine as spoken, e.g. 'Machine 4'.")
    problem: str = Field(description="Short description of the fault, in English.")


@register("create_work_order", CreateWorkOrder, "Open a breakdown work order on a machine and start its downtime clock.")
class _CreateWorkOrder:
    @staticmethod
    def facts(d, plant, speaker, now):
        mid, m = _machine(plant, d.machine)
        return {"machine_id": mid, "machine": m["name"], "status": m["status"], "repeat_n": len(_repeat_faults(plant, mid, d.problem, now))}

    @staticmethod
    def read_back(d, f):
        return f"Work order for {f['machine']}: {d.problem}. Correct?"

    @staticmethod
    def commit(d, f, tx):
        wo = tx.plant.next_id("WO")
        tx.write(
            "work_orders",
            wo,
            {"machine_id": f["machine_id"], "problem": d.problem, "status": "open",
             "opened_by": tx.speaker, "opened_at": tx.now.isoformat(timespec="seconds")},
            "open work order",
        )
        tx.patch("machines", f["machine_id"], {"status": "down"}, "mark machine down")
        say = f"Work order {wo} opened for {f['machine']}. Downtime clock started."
        repeat = _repeat_faults(tx.plant, f["machine_id"], d.problem, tx.now)
        if len(repeat) >= 2:  # the pattern watcher: same fault again within 60 days
            lots = sorted({r["lot"] for r in repeat if r.get("lot")})
            same_lot = f" and the {repeat[0]['part']}s fitted came from lot {lots[0]}" if len(lots) == 1 else ""
            review = tx.plant.next_id("RCA")
            tx.write("reviews", review,
                     {"machine_id": f["machine_id"], "kind": "root-cause review", "trigger": wo,
                      "finding": f"{len(repeat) + 1} {d.problem} faults in 60 days{same_lot}",
                      "earlier": [r["date"] for r in repeat], "lots": lots, "status": "open"},
                     "open root-cause review")
            tx.notify("maintenance_manager",
                      f"Repeat fault on {f['machine']}: {len(repeat) + 1} leaks in 60 days{same_lot}. Root-cause review {review} opened.")
            say += f" This is leak number {len(repeat) + 1} on this machine in 60 days{same_lot}; root-cause review {review} is open."
        return say


def _repeat_faults(plant: Plant, machine_id: str, problem: str, now: datetime) -> list[dict]:
    """Past repairs on this machine within 60 days that share a key word with this fault."""
    words = {w for w in norm(problem).split() if len(w) > 3} & {"leak", "seal", "hydraulic", "bearing", "vibration", "overheat"}
    out = []
    for r in plant.repair_history:
        recent = (now.date() - datetime.fromisoformat(r["date"]).date()).days <= 60
        if r["machine_id"] == machine_id and recent and words & set(norm(r["problem"]).split()):
            out.append(r)
    return out


@register("request_lockout_permit", MachineOnly, "Ask for a lockout (LOTO) permit on a machine before repair work. Needs the maintenance supervisor.")
class _RequestPermit:
    @staticmethod
    def facts(d, plant, speaker, now):
        return _lock_facts(plant, d.machine)

    @staticmethod
    def read_back(d, f):
        return f"Lockout permit for {f['machine']}. Points to lock: {f['required_names']}. Shall I ask the supervisor?"

    @staticmethod
    def commit(d, f, tx):
        pid = tx.plant.next_id("LOTO")
        tx.write(
            "lockout_permits",
            pid,
            {"machine_id": f["machine_id"], "status": "open", "required": f["required"], "locks": {},
             "zero_energy": False, "requested_by": tx.speaker, "approved_by": tx.approver,
             "opened_at": tx.now.isoformat(timespec="seconds")},
            "open lockout permit",
        )
        if tx.plant.get("machines", f["machine_id"])["status"] in ("running", "idle"):
            tx.patch("machines", f["machine_id"], {"status": "locked out"}, "mark machine locked out")
        return f"Lockout permit {pid} approved by {tx.name(tx.approver)}. Lock out: {f['required_names']}."


class LockPoint(BaseModel):
    machine: str = Field(description="Machine as spoken, e.g. 'Machine 4'.")
    energy_point: str = Field(description="The isolation point as the worker finally said it, after any self-correction, e.g. 'hydraulic valve 2', 'electrical', 'pneumatic'.")


def _point_facts(d, plant):
    f = _lock_facts(plant, d.machine)
    point = plant.resolve_energy_point(f["machine_id"], d.energy_point)
    f.update(
        point_on_list=point is not None,
        point_id=point["id"] if point else "",
        point_name=point["name"] if point else d.energy_point,
        already_locked=bool(point and point["id"] in f["locks_on"]),
    )
    return f


@register("record_lock", LockPoint, "Record one lock applied to one isolation point of a machine under its open lockout permit.")
class _RecordLock:
    @staticmethod
    def facts(d, plant, speaker, now):
        return _point_facts(d, plant)

    @staticmethod
    def read_back(d, f):
        return f"{f['point_name']} locked on {f['machine']}. Correct?"

    @staticmethod
    def commit(d, f, tx):
        permit = tx.plant.get("lockout_permits", f["permit_id"])
        locks = {**permit["locks"], f["point_id"]: {"by": tx.speaker, "at": tx.now.isoformat(timespec="seconds")}}
        tx.patch("lockout_permits", f["permit_id"], {"locks": locks}, "record lock")
        after = _lock_facts(tx.plant, f["machine_id"])
        head = f"{f['point_name']} locked. {len(after['locks_on'])} of {len(after['required'])} locks applied."
        if after["missing"]:
            return f"{head} Still to lock: {after['missing_names']}."
        return f"{head} Do the try-start and tell me the result."


@register("remove_lock", LockPoint, "Record one lock taken off an isolation point when the repair is finished.")
class _RemoveLock:
    @staticmethod
    def facts(d, plant, speaker, now):
        return _point_facts(d, plant)

    @staticmethod
    def read_back(d, f):
        return f"Lock off {f['point_name']} on {f['machine']}. Correct?"

    @staticmethod
    def commit(d, f, tx):
        permit = tx.plant.get("lockout_permits", f["permit_id"])
        locks = {k: v for k, v in permit["locks"].items() if k != f["point_id"]}
        tx.patch("lockout_permits", f["permit_id"], {"locks": locks, "zero_energy": False}, "remove lock")
        left = [k for k in locks]
        return f"Lock off {f['point_name']}. {len(left)} still on." if left else f"Lock off {f['point_name']}. All locks are off; you can ask for restart."


@register("verify_zero_energy", MachineOnly, "Record that the try-start showed no movement (zero energy) after all locks are applied.")
class _VerifyZeroEnergy:
    @staticmethod
    def facts(d, plant, speaker, now):
        return _lock_facts(plant, d.machine)

    @staticmethod
    def read_back(d, f):
        return f"Try-start done on {f['machine']}, no movement. Correct?"

    @staticmethod
    def commit(d, f, tx):
        tx.patch("lockout_permits", f["permit_id"], {"zero_energy": True}, "confirm zero energy")
        return f"{len(f['locks_on'])} locks applied, zero energy confirmed. Safe to work."


@register("request_restart", MachineOnly, "Ask to hand a machine back to production and restart it. Refused while any lock is still on. Needs the production supervisor.")
class _RequestRestart:
    @staticmethod
    def facts(d, plant, speaker, now):
        return _lock_facts(plant, d.machine)

    @staticmethod
    def read_back(d, f):
        return f"Restart {f['machine']}: all locks are off. Shall I ask the production supervisor?"

    @staticmethod
    def commit(d, f, tx):
        if f["permit_id"]:
            tx.patch("lockout_permits", f["permit_id"],
                     {"status": "closed", "closed_at": tx.now.isoformat(timespec="seconds")}, "close lockout permit")
        minutes = None
        for wo in tx.plant.find("work_orders", machine_id=f["machine_id"], status="open"):
            minutes = max(1, round((tx.now - datetime.fromisoformat(wo["opened_at"])).total_seconds() / 60))
            tx.patch("work_orders", wo["id"],
                     {"status": "closed", "closed_at": tx.now.isoformat(timespec="seconds"), "downtime_minutes": minutes},
                     "close work order")
        tx.patch("machines", f["machine_id"], {"status": "running"}, "accept machine back")
        tail = f" Work order closed, downtime {minutes} minute{'' if minutes == 1 else 's'}." if minutes is not None else ""
        return f"Restart of {f['machine']} approved by {tx.name(tx.approver)}. Permit closed.{tail}"


# ======================================================== B · Confined space


def _space(plant: Plant, spoken: str) -> tuple[str, dict | None]:
    s = norm(spoken)
    for sid, sp in plant.spaces.items():
        if s in (norm(sid), norm(sp["name"])) or norm(sid) in s:
            return sid, sp
    return spoken, None


class ConfinedEntry(BaseModel):
    space_id: str = Field(description="Confined space as spoken, e.g. 'Tank 2'.")
    oxygen_pct: float = Field(description="Oxygen reading in percent, e.g. 20.8.")
    h2s_ppm: float = Field(description="Hydrogen sulphide reading in ppm, e.g. 0.")


class SpaceOnly(BaseModel):
    space_id: str = Field(description="Confined space as spoken, e.g. 'Tank 2'.")


def _space_facts(d, plant, now):
    sid, sp = _space(plant, d.space_id)
    permit = plant.open_entry_permit(sid) if sp else None
    lim = (sp or {}).get("limits", {})
    return {
        "space_id": sid,
        "space": sp["name"] if sp else d.space_id,
        "space_known": sp is not None,
        "oxygen_min": float(lim.get("oxygen_min", 0)),
        "oxygen_max": float(lim.get("oxygen_max", 0)),
        "h2s_max": float(lim.get("h2s_max", 0)),
        "check_in_minutes": (sp or {}).get("check_in_minutes", 10),
        "entry_open": permit is not None,
        "permit_id": permit["id"] if permit else "",
    }


@register("request_confined_entry", ConfinedEntry, "Record gas readings and ask for a confined-space entry permit. Entry is blocked if a reading is outside limits. Needs the safety officer.")
class _ConfinedEntry:
    @staticmethod
    def facts(d, plant, speaker, now):
        return _space_facts(d, plant, now)

    @staticmethod
    def read_back(d, f):
        return f"Entry to {f['space']}: oxygen {d.oxygen_pct} percent, H2S {d.h2s_ppm} ppm. Shall I ask the safety officer?"

    @staticmethod
    def commit(d, f, tx):
        pid = tx.plant.next_id("EP")
        nxt = tx.now + timedelta(minutes=f["check_in_minutes"])
        tx.write(
            "entry_permits",
            pid,
            {"space_id": f["space_id"], "status": "open", "entrant": tx.speaker, "approved_by": tx.approver,
             "readings": [{"oxygen_pct": d.oxygen_pct, "h2s_ppm": d.h2s_ppm, "at": tx.now.isoformat(timespec="seconds")}],
             "entered_at": tx.now.isoformat(timespec="seconds"),
             "next_check_in": nxt.isoformat(timespec="seconds"), "missed": 0},
            "open entry permit",
        )
        return f"Entry approved by {tx.name(tx.approver)} and logged, {hhmm(tx.now)}. Next check-in {hhmm(nxt)}."


@register("confined_check_in", SpaceOnly, "Record a check-in from the person inside a confined space.")
class _CheckIn:
    @staticmethod
    def facts(d, plant, speaker, now):
        return _space_facts(d, plant, now)

    @staticmethod
    def read_back(d, f):
        return f"Check-in for {f['space']}, all OK?"

    @staticmethod
    def commit(d, f, tx):
        nxt = tx.now + timedelta(minutes=f["check_in_minutes"])
        tx.patch("entry_permits", f["permit_id"],
                 {"last_check_in": tx.now.isoformat(timespec="seconds"),
                  "next_check_in": nxt.isoformat(timespec="seconds"), "missed": 0}, "check-in")
        return f"Check-in logged, {hhmm(tx.now)}. Next check-in {hhmm(nxt)}."


@register("confined_exit", SpaceOnly, "Record that the entrant is out of the confined space and close the entry permit.")
class _Exit:
    @staticmethod
    def facts(d, plant, speaker, now):
        return _space_facts(d, plant, now)

    @staticmethod
    def read_back(d, f):
        return f"You are out of {f['space']}. Close the permit?"

    @staticmethod
    def commit(d, f, tx):
        tx.patch("entry_permits", f["permit_id"],
                 {"status": "closed", "exited_at": tx.now.isoformat(timespec="seconds")}, "close entry permit")
        return f"Exit logged at {hhmm(tx.now)}. Permit closed."


# ========================================================== D · Goods receipt


class GoodsReceipt(BaseModel):
    invoice_no: str = Field(description="Supplier invoice number, digits only, e.g. '7719'.")
    received_qty: int = Field(ge=0, description="Units physically received (counted off the truck), including damaged ones.")
    damaged_qty: int = Field(default=0, ge=0, description="How many of the received units are damaged.")


@register("record_goods_receipt", GoodsReceipt, "Record a delivery at the dock against the supplier invoice. Short or damaged deliveries need the stores supervisor.")
class _GoodsReceipt:
    @staticmethod
    def facts(d, plant, speaker, now):
        inv_no = "".join(c for c in d.invoice_no if c.isdigit()) or d.invoice_no
        inv = plant.invoices.get(inv_no)
        existing = plant.find("goods_receipts", invoice_no=inv_no)
        qty = inv["qty"] if inv else 0
        return {
            "invoice_no": inv_no,
            "invoice_known": inv is not None,
            "invoiced_qty": qty,
            "item": inv["item"] if inv else "",
            "unit": inv["unit"] if inv else "",
            "po": inv["po"] if inv else "",
            "shortage": max(0, qty - d.received_qty),
            "accepted_qty": max(0, d.received_qty - d.damaged_qty),
            "already_received": bool(existing),
            "existing_grn": existing[0]["id"] if existing else "",
        }

    @staticmethod
    def read_back(d, f):
        dmg = f", {d.damaged_qty} damaged" if d.damaged_qty else ""
        return (f"Invoice {spell(f['invoice_no'])}: {d.received_qty} {f['unit']} of {f['item']} received{dmg}. Correct?")

    @staticmethod
    def commit(d, f, tx):
        grn = tx.plant.next_id("GRN")
        tx.write(
            "goods_receipts",
            grn,
            {"invoice_no": f["invoice_no"], "po": f["po"], "item": f["item"], "received_qty": d.received_qty,
             "damaged_qty": d.damaged_qty, "accepted_qty": f["accepted_qty"], "received_by": tx.speaker,
             "accepted_by": tx.approver, "at": tx.now.isoformat(timespec="seconds")},
            "create goods receipt",
        )
        parts = [f"{d.received_qty} received"]
        if f["shortage"] or d.damaged_qty:
            tx.write(
                "discrepancy_notes",
                tx.plant.next_id("DN"),
                {"invoice_no": f["invoice_no"], "grn": grn, "shortage": f["shortage"], "damaged": d.damaged_qty},
                "raise shortage and damage note",
            )
            if d.damaged_qty:
                parts.append(f"{d.damaged_qty} damaged")
            if f["shortage"]:
                parts.append(f"shortage of {f['shortage']} noted on invoice {f['invoice_no']}")
        stock = tx.plant.get("stock", f["item"]) or {"qty": 0, "unit": f["unit"]}
        new_qty = stock["qty"] + f["accepted_qty"]
        tx.write("stock", f["item"], {**stock, "qty": new_qty}, "update stock")
        return f"{', '.join(parts)}. Stock of {f['item']} is now {new_qty} {f['unit']}."


# ======================================================= F · Inspection round


class Reading(BaseModel):
    machine: str = Field(description="Machine as spoken, e.g. 'Pump 7'.")
    parameter: Literal["vibration", "temperature"] = Field(description="What was measured.")
    value: float = Field(description="The reading, e.g. 6.2 (vibration in mm/s, temperature in °C).")
    note: str = Field(default="", description="Anything else the technician said about the machine, in English.")


class NoFields(BaseModel):
    pass


def _round_facts(plant: Plant, speaker: str) -> dict:
    rnd = plant.open_round_for(speaker)
    route = rnd["machines"] if rnd else []
    done = rnd["done"] if rnd else []
    skipped = [m for m in route if m not in done]
    mname = lambda mid: plant.get("machines", mid)["name"]  # noqa: E731
    return {
        "round_open": rnd is not None,
        "round_id": rnd["id"] if rnd else "",
        "route": route,
        "done": done,
        "skipped": skipped,
        "skipped_names": names([mname(m) for m in skipped]),
        "total": len(route),
    }


@register("log_reading", Reading, "Log one inspection reading against a machine on the technician's open round. An abnormal reading raises a work order.")
class _LogReading:
    @staticmethod
    def facts(d, plant, speaker, now):
        mid, m = _machine(plant, d.machine)
        f = _round_facts(plant, speaker)
        limit = float(m.get("limits", {}).get(d.parameter, 0))
        f.update(machine_id=mid, machine=m["name"], on_route=mid in f["route"], limit=limit,
                 abnormal=bool(limit and d.value > limit), done_n=len(f["done"]), unit_txt="mm/s" if d.parameter == "vibration" else "°C")
        return f

    @staticmethod
    def read_back(d, f):
        return f"{f['machine']} {d.parameter} {d.value}. Correct?"

    @staticmethod
    def commit(d, f, tx):
        tx.write(
            "readings",
            tx.plant.next_id("RD"),
            {"machine_id": f["machine_id"], "round_id": f["round_id"], "parameter": d.parameter, "value": d.value,
             "note": d.note, "by": tx.speaker, "at": tx.now.isoformat(timespec="seconds")},
            "log reading",
        )
        done = f["done"] if f["machine_id"] in f["done"] else [*f["done"], f["machine_id"]]
        tx.patch("inspection_rounds", f["round_id"], {"done": done}, "mark machine inspected")
        head = f"{f['machine']} logged."
        if f["abnormal"]:
            wo = tx.plant.next_id("WO")
            tx.write(
                "work_orders",
                wo,
                {"machine_id": f["machine_id"], "status": "open", "opened_by": tx.speaker,
                 "problem": f"{d.parameter} {d.value} above limit {f['limit']}. {d.note}".strip(),
                 "opened_at": tx.now.isoformat(timespec="seconds")},
                "open work order",
            )
            tx.notify("maintenance_planner", f"{f['machine']} {d.parameter} {d.value} is above the limit of {f['limit']}. Work order {wo} raised.")
            head = f"{f['machine']} above limit; work order {wo} raised."
        left = [m for m in f["route"] if m not in done]
        nxt = f" Next: {tx.plant.get('machines', left[0])['name']}." if left else " That was the last one; you can close the round."
        return f"{head} {len(done)} of {f['total']} done.{nxt}"


@register("close_round", NoFields, "Close the technician's inspection round. Refused if any machine on the route was skipped.")
class _CloseRound:
    @staticmethod
    def facts(d, plant, speaker, now):
        return _round_facts(plant, speaker)

    @staticmethod
    def read_back(d, f):
        return f"Close the round, {f['total']} of {f['total']} machines done?"

    @staticmethod
    def commit(d, f, tx):
        tx.patch("inspection_rounds", f["round_id"],
                 {"status": "closed", "closed_at": tx.now.isoformat(timespec="seconds")}, "close round")
        return f"Round complete: {f['total']} of {f['total']} machines."


# ============================================================ G · Failed part


class WarrantyClaim(BaseModel):
    machine: str = Field(description="Machine the failed part is fitted on, e.g. 'Machine 4'.")
    part: str = Field(description="The failed part in English, e.g. 'servo motor'.")
    fault: str = Field(default="failed", description="What went wrong, in English.")


@register("file_warranty_claim", WarrantyClaim, "For a failed part: check its warranty, book the maker's service visit, file the claim and reserve a spare. Out-of-warranty parts are routed to the maintenance manager, not filed.")
class _WarrantyClaim:
    @staticmethod
    def facts(d, plant, speaker, now):
        mid, m = _machine(plant, d.machine)
        p = plant.installed_part(mid, d.part)
        ends = datetime.fromisoformat(p["warranty_ends"]).date() if p else now.date()
        return {
            "machine_id": mid,
            "machine": m["name"],
            "part": p["part"] if p else d.part,
            "part_known": p is not None,
            "serial": p["serial"] if p else "",
            "maker": p["maker"] if p else "",
            "warranty_ends": ends.isoformat(),
            "in_warranty": bool(p and now.date() <= ends),
            "days_out": max(0, (now.date() - ends).days),
        }

    @staticmethod
    def read_back(d, f):
        state = f"in warranty until {f['warranty_ends']}" if f["in_warranty"] else f"out of warranty since {f['warranty_ends']}"
        return f"{f['part']} serial {spell(f['serial'])} on {f['machine']}: {d.fault}, {state}. Go ahead?"

    @staticmethod
    def commit(d, f, tx):
        visit_at = (tx.now + timedelta(days=1)).replace(hour=10, minute=0, second=0, microsecond=0)
        tx.write(
            "service_visits",
            tx.plant.next_id("SV"),
            {"machine_id": f["machine_id"], "maker": f["maker"], "serial": f["serial"], "paid": not f["in_warranty"],
             "at": visit_at.isoformat(timespec="minutes"), "approved_by": tx.approver},
            "book service visit",
        )
        reserved = ""
        stock = tx.plant.get("stock", f["part"])
        if stock and stock["qty"] > 0:
            tx.write("reservations", tx.plant.next_id("RS"),
                     {"item": f["part"], "qty": 1, "for": f["machine_id"], "by": tx.speaker}, "reserve spare")
            reserved = f" One spare {f['part']} reserved."
        if not f["in_warranty"]:
            return f"Paid visit approved by {tx.name(tx.approver)}. Engineer booked tomorrow 10 AM. No warranty claim filed.{reserved}"
        claim = tx.plant.next_id("CL", start=5520)
        tx.write(
            "warranty_claims",
            claim,
            {"machine_id": f["machine_id"], "part": f["part"], "serial": f["serial"], "maker": f["maker"],
             "fault": d.fault, "filed_by": tx.speaker, "at": tx.now.isoformat(timespec="seconds")},
            "file warranty claim",
        )
        return f"Engineer booked tomorrow 10 AM; claim {claim} filed.{reserved}"


# ================================================ Spares, line-side stock, schedule


class ReserveSpare(BaseModel):
    item: str = Field(description="Spare part in English, e.g. 'main seal'.")
    qty: int = Field(default=1, ge=1, description="How many to reserve.")
    machine: str = Field(description="Machine the spare is for, e.g. 'Machine 4'.")


@register("reserve_spares", ReserveSpare, "Reserve a spare part from stores for a repair, so nobody else takes it.")
class _ReserveSpare:
    @staticmethod
    def facts(d, plant, speaker, now):
        mid, m = _machine(plant, d.machine)
        item = plant.resolve_item(d.item)
        stock = plant.get("stock", item) if item else None
        return {"machine_id": mid, "machine": m["name"], "item_known": item is not None, "item": item or d.item,
                "unit": (stock or {}).get("unit", ""), "free": plant.stock_free(item) if item else 0}

    @staticmethod
    def read_back(d, f):
        return f"Reserve {d.qty} {f['item']} for {f['machine']}. Correct?"

    @staticmethod
    def commit(d, f, tx):
        rs = tx.plant.next_id("RS")
        tx.write("reservations", rs, {"item": f["item"], "qty": d.qty, "for": f["machine_id"], "by": tx.speaker,
                                      "status": "held", "at": tx.now.isoformat(timespec="seconds")}, "reserve spare")
        return f"{d.qty} {f['item']} reserved for {f['machine']} ({rs}). {f['free'] - d.qty} left free in stores."


class LinePick(BaseModel):
    station: str = Field(description="Line station as spoken, e.g. 'Station 3'.")
    item: str = Field(description="Part that is running low, in English, e.g. 'M8 bolt'.")
    qty: int = Field(default=0, ge=0, description="How many to bring. 0 means refill to the station's normal level.")


def _station_facts(plant: Plant, spoken_station: str, spoken_item: str) -> dict:
    sid = plant.resolve_station(spoken_station)
    item = plant.resolve_item(spoken_item)
    line = plant.get("line_stock", sid) if sid else None
    slot = (line or {}).get("items", {}).get(item, {}) if item else {}
    return {"station_id": sid or spoken_station, "station": (line or {}).get("name", spoken_station),
            "station_known": sid is not None, "item": item or spoken_item, "item_known": item is not None,
            "line_qty": slot.get("qty", 0), "line_min": slot.get("min", 0), "unit": slot.get("unit", "piece"),
            "stores_free": plant.stock_free(item) if item else 0}


@register("request_line_pick", LinePick, "A station is running short: raise a pick from stores to the line and tell the forklift driver.")
class _LinePick:
    @staticmethod
    def facts(d, plant, speaker, now):
        f = _station_facts(plant, d.station, d.item)
        qty = d.qty or max(f["line_min"] * 3 - f["line_qty"], 1)  # refill to three times the trigger level
        open_pick = [p for p in plant.find("picks", status="open") if p["station_id"] == f["station_id"] and p["item"] == f["item"]]
        f.update(qty=qty, already_open=bool(open_pick), open_pick=open_pick[0]["id"] if open_pick else "")
        return f

    @staticmethod
    def read_back(d, f):
        return f"{f['station']} has {f['line_qty']} {f['item']} left. Bring {f['qty']} from stores?"

    @staticmethod
    def commit(d, f, tx):
        pk = tx.plant.next_id("PK")
        tx.write("picks", pk, {"station_id": f["station_id"], "item": f["item"], "qty": f["qty"], "status": "open",
                               "requested_by": tx.speaker, "at": tx.now.isoformat(timespec="seconds")}, "raise line pick")
        tx.notify("forklift_driver", f"Pick {pk}: {f['qty']} {f['item']} from stores to {f['station']}.")
        return f"Pick {pk} raised: {f['qty']} {f['item']} to {f['station']}. The forklift driver has been told."


class LineDelivery(BaseModel):
    item: str = Field(description="What was delivered, e.g. 'M8 bolt pallet'.")
    station: str = Field(description="Where the driver says they dropped it, e.g. 'Station 3'.")


@register("confirm_line_delivery", LineDelivery, "The forklift driver dropped a pallet at a line station: check it against the open pick and move the stock.")
class _LineDelivery:
    @staticmethod
    def facts(d, plant, speaker, now):
        item = plant.resolve_item(d.item)
        sid = plant.resolve_station(d.station)
        picks = [p for p in plant.find("picks", status="open") if p["item"] == item]
        pick = picks[0] if picks else None
        target = plant.get("line_stock", pick["station_id"]) if pick else None
        return {"item": item or d.item, "pick_open": pick is not None, "pick_id": pick["id"] if pick else "",
                "qty": pick["qty"] if pick else 0, "station_id": sid or d.station,
                "station": plant.stations.get(sid, {}).get("name", d.station),
                "pick_station_id": pick["station_id"] if pick else "",
                "pick_station": (target or {}).get("name", ""), "right_station": bool(pick and sid == pick["station_id"])}

    @staticmethod
    def read_back(d, f):
        return f"{f['qty']} {f['item']} dropped at {f['station']}. Correct?"

    @staticmethod
    def commit(d, f, tx):
        stock = tx.plant.get("stock", f["item"])
        tx.write("stock", f["item"], {**stock, "qty": stock["qty"] - f["qty"]}, "issue from stores")
        line = tx.plant.get("line_stock", f["station_id"])
        items = {k: dict(v) for k, v in line["items"].items()}
        items[f["item"]]["qty"] = items[f["item"]]["qty"] + f["qty"]
        tx.patch("line_stock", f["station_id"], {"items": items}, "receive at line")
        tx.patch("picks", f["pick_id"], {"status": "done", "delivered_by": tx.speaker,
                                          "delivered_at": tx.now.isoformat(timespec="seconds")}, "close pick")
        for pid, p in tx.plant.people.items():
            if p.get("station") == f["station_id"]:
                tx.notices.append(("@" + pid, f"{f['qty']} {f['item']} delivered to {f['station']}."))
        nxt = [p for p in tx.plant.find("picks", status="open") if p["id"] != f["pick_id"]]
        tail = f" Next: {nxt[0]['qty']} {nxt[0]['item']} to {tx.plant.stations[nxt[0]['station_id']]['name']}." if nxt else " No more picks open."
        return f"{f['station']} delivered: {items[f['item']]['qty']} {f['item']} line-side, {stock['qty'] - f['qty']} left in stores.{tail}"


class MoveJob(BaseModel):
    order: str = Field(description="Production order number, digits only, e.g. '7731'.")
    to_machine: str = Field(description="Machine to move the job to, e.g. 'Machine 6'.")


@register("move_job", MoveJob, "A machine is down: move its production order to another machine so it still ships on time. Needs the production planner.")
class _MoveJob:
    @staticmethod
    def facts(d, plant, speaker, now):
        no = "".join(c for c in d.order if c.isdigit()) or d.order
        order = plant.get("orders", no)
        to = plant.resolve_machine(d.to_machine)
        target = plant.get("machines", to) if to else None
        src = plant.get("machines", order["machine_id"]) if order else None
        return {"order_no": no, "order_known": order is not None, "to_machine_id": to or d.to_machine,
                "to_machine": (target or {}).get("name", d.to_machine), "to_known": target is not None,
                "from_machine_id": (order or {}).get("machine_id", ""), "from_machine": (src or {}).get("name", ""),
                "same_machine": bool(order and to == order["machine_id"]),
                "target_free": bool(target and target["status"] in ("idle", "running") and not plant.open_lockout_permit(to)),
                "target_status": (target or {}).get("status", ""), "target_locked": bool(to and plant.open_lockout_permit(to)), "target_locked_text": " with a lockout permit open" if to and plant.open_lockout_permit(to) else "",
                "part": (order or {}).get("part", ""), "qty_left": (order or {}).get("qty_left", 0),
                "due": (order or {}).get("due", ""), "mould": (order or {}).get("mould", "")}

    @staticmethod
    def read_back(d, f):
        return (f"Move order {spell(f['order_no'])}, {f['qty_left']} {f['part']}s due {f['due']}, from {f['from_machine']} "
                f"to {f['to_machine']} with mould {f['mould']}. Shall I ask the planner?")

    @staticmethod
    def commit(d, f, tx):
        tx.patch("orders", f["order_no"], {"machine_id": f["to_machine_id"], "moved_from": f["from_machine_id"],
                                           "moved_by": tx.speaker, "approved_by": tx.approver}, "reschedule order")
        tx.patch("machines", f["to_machine_id"], {"status": "setup"}, "start setup")
        for pid, p in tx.plant.people.items():
            if p.get("station") == f["to_machine_id"]:
                tx.notices.append(("@" + pid, f"Set up {f['to_machine']} for order {f['order_no']}: mould {f['mould']}, "
                                              f"{f['qty_left']} {f['part']}s, due {f['due']}. The mould is in the tool room."))
        return (f"Order {f['order_no']} moved to {f['to_machine']} with {tx.name(tx.approver)}'s OK. The setter has been told to "
                f"fit mould {f['mould']}. Still due {f['due']}.")


# ======================================================= Bike line: steps and release


def _item(step: dict) -> str:
    """What a checklist step is about, in plain words: 'rear brake cable'."""
    return step.get("item") or step["name"].lower()


def _num(x: float) -> str:
    return f"{x:g}"


def _bike_ctx(plant: Plant, speaker: str, spoken_station: str, spoken_bike: str) -> dict:
    """The station the speaker works at (or names) and the bike standing there (or named)."""
    sid = plant.resolve_bike_station(spoken_station) if spoken_station else None
    sid = sid or plant.people.get(speaker, {}).get("station", "")
    serial = "".join(c for c in spoken_bike if c.isdigit()) if spoken_bike else ""
    serial = serial if serial in plant.table("bikes") else (plant.bike_at(sid) or "")
    st = plant.bike_line["stations"].get(sid, {})
    bike = plant.get("bikes", serial) if serial else None
    done = (bike or {}).get("done", {}).get(sid, [])
    steps = st.get("steps", [])
    missing = [s for s in steps if s["id"] not in done]
    return {"station_id": sid, "station": st.get("name", spoken_station or "this station"), "station_known": bool(st),
            "bike": serial, "bike_here": bool(bike and bike["station"] == sid and bike["status"] == "on line"),
            "done_ids": done, "missing": [s["id"] for s in missing], "missing_names": names([_item(s) for s in missing]),
            "first_missing": _item(missing[0]) if missing else "", "next_instruction": missing[0]["instruction"] if missing else "",
            "step_names": names([s["name"].lower() for s in steps]), "held": bool(bike and bike.get("held"))}


class RecordStep(BaseModel):
    step: str = Field(description="The checklist step as the worker said it, e.g. 'front brake fitted', 'rear cable', 'anchor bolt', 'torque'.")
    value: float | None = Field(default=None, description="A reading the worker said for this step, e.g. 7 for a torque of 7 N·m. Leave empty if none was said.")
    bike: str = Field(default="", description="Bike serial if the worker said one, digits only. Empty means the bike at their station.")
    station: str = Field(default="", description="Station name if the worker said one. Empty means their own station.")


@register("record_step", RecordStep, "Record one checklist step done on the bike at the worker's station, with a reading if the step needs one (torque).")
class _RecordStep:
    @staticmethod
    def facts(d, plant, speaker, now):
        f = _bike_ctx(plant, speaker, d.station, d.bike)
        step = plant.resolve_step(f["station_id"], d.step)
        rng = (step or {}).get("value") or {}
        f.update(step_known=step is not None, step_id=(step or {}).get("id", ""), step_name=(step or {}).get("name", d.step),
                 already_done=bool(step and step["id"] in f["done_ids"]), needs_value=bool(rng),
                 has_value=d.value is not None, value_num=float(d.value or 0), min=float(rng.get("min", 0)),
                 max=float(rng.get("max", 0)), unit=rng.get("unit", ""), step_item=_item(step) if step else d.step,
                 value_txt=_num(float(d.value or 0)), min_txt=_num(float(rng.get("min", 0))), max_txt=_num(float(rng.get("max", 0))),
                 done_n=len(f["done_ids"]), steps_n=len(f["missing"]) + len(f["done_ids"]),
                 range_txt=f"{(step or {}).get('item', 'reading')} must be {_num(float(rng['min']))} to {_num(float(rng['max']))} {rng.get('unit', '')}" if rng else "")
        return f

    @staticmethod
    def read_back(d, f):
        reading = f" at {d.value:g} {f['unit']}" if f["needs_value"] and d.value is not None else ""
        return f"{f['step_name']}{reading}, bike {spell(f['bike'])}."

    @staticmethod
    def commit(d, f, tx):
        bike = tx.plant.get("bikes", f["bike"])
        done = {k: list(v) for k, v in bike["done"].items()}
        done.setdefault(f["station_id"], []).append(f["step_id"])
        values = dict(bike["values"])
        if f["needs_value"]:
            values[f["step_id"]] = d.value
            tx.write("bike_readings", tx.plant.next_id("BR"), {"bike": f["bike"], "step": f["step_name"], "value": d.value,
                                                                "unit": f["unit"], "by": tx.speaker, "at": tx.now.isoformat(timespec="seconds")},
                     "record reading")
        tx.patch("bikes", f["bike"], {"done": done, "values": values}, "record step")
        steps = tx.plant.bike_line["stations"][f["station_id"]]["steps"]
        left = [s for s in steps if s["id"] not in done[f["station_id"]]]
        reading = f" at {d.value:g} {f['unit']}" if f["needs_value"] else ""
        head = f"{f['step_name']}{reading} recorded on bike {f['bike']}."
        if left:
            nxt = left[0]
            rng = nxt.get("value")
            tail = f" Range is {rng['min']:g} to {rng['max']:g} {rng['unit']}." if rng else ""
            return f"{head} Next: {nxt['instruction']}{tail}"
        return f"{head} All steps at {f['station']} are done. Say 'next bike' to send it on."


class ReleaseBike(BaseModel):
    bike: str = Field(default="", description="Bike serial if the worker said one, digits only. Empty means the bike at their station.")
    station: str = Field(default="", description="Station name if the worker said one. Empty means their own station.")


@register("release_bike", ReleaseBike, "The worker asks for the next bike: send the bike at their station on to the next station. Refused while any step at this station is not recorded.")
class _ReleaseBike:
    @staticmethod
    def facts(d, plant, speaker, now):
        f = _bike_ctx(plant, speaker, d.station, d.bike)
        order = plant.bike_order
        i = order.index(f["station_id"]) if f["station_id"] in order else -1
        nxt = order[i + 1] if 0 <= i < len(order) - 1 else ""
        prev = order[i - 1] if i > 0 else ""
        f.update(next_station_id=nxt, next_station=plant.bike_line["stations"].get(nxt, {}).get("name", "finished goods"),
                 next_busy=bool(nxt and plant.bike_at(nxt)), next_bike=plant.bike_at(nxt) or "" if nxt else "",
                 prev_station_id=prev, more=f" and {len(f['missing']) - 1} more step{'s' if len(f['missing']) > 2 else ''}" if len(f["missing"]) > 1 else "")
        return f

    @staticmethod
    def read_back(d, f):
        return f"Send bike {spell(f['bike'])} on to {f['next_station']}."

    @staticmethod
    def hold(d, f, tx):
        """The release was refused: record that the bike is held here, and why."""
        if not f["bike_here"] or f["held"]:
            return
        hid = tx.plant.next_id("HOLD")
        tx.write("holds", hid, {"bike": f["bike"], "station": f["station"], "missing": f["missing_names"],
                                "first_missing": f["first_missing"], "status": "open", "raised_by": "plant rule",
                                "at": tx.now.isoformat(timespec="seconds")}, "hold bike")
        tx.patch("bikes", f["bike"], {"held": {"hold": hid, "station": f["station_id"], "reason": f"{f['first_missing']} not recorded"}}, "hold bike")

    @staticmethod
    def commit(d, f, tx):
        bike = tx.plant.get("bikes", f["bike"])
        to = f["next_station_id"]
        tx.patch("bikes", f["bike"], {"station": to or "done", "status": "on line" if to else "finished", "held": None}, "release bike")
        said = f"Bike {f['bike']} released to {f['next_station']}."
        if bike.get("held"):  # a miss was caught here and has now been fixed: close the hold and tell the team leader
            hid = bike["held"]["hold"]
            tx.patch("holds", hid, {"status": "fixed at station", "closed_at": tx.now.isoformat(timespec="seconds")}, "close hold")
            tx.notify("line_team_leader", f"{f['station']} caught a miss on bike {f['bike']}: {bike['held']['reason']}. "
                                          f"Fixed at the station by {tx.name(tx.speaker)} and released to {f['next_station']}.")
            said += " Your team leader has been told the miss was caught and fixed here."
        # pull the next bike forward if it has finished the station before
        prev = f["prev_station_id"]
        waiting = tx.plant.bike_at(prev) if prev else None
        if waiting:
            wb = tx.plant.get("bikes", waiting)
            prev_steps = [s["id"] for s in tx.plant.bike_line["stations"][prev]["steps"]]
            if all(s in wb["done"].get(prev, []) for s in prev_steps):
                tx.patch("bikes", waiting, {"station": f["station_id"]}, "move bike")
                said += f" Next: bike {waiting} is coming to you."
        return said


# What each action looks up, and where: the "Looked up" step a page shows. Templates use the facts
# the gateway gathered for the rules, so a line here is exactly what the rules were given.
LOOKUPS: dict[str, list[tuple[str, str]]] = {
    "record_step": [("Production system", "Bike {bike} at {station}: {done_n} of {steps_n} steps recorded"),
                    ("Plant rules", "{range_txt}")],
    "release_bike": [("Production system", "Bike {bike} at {station}, still to record: {missing_names}"),
                     ("Production system", "Next station: {next_station}")],
    "log_reading": [("Maintenance system", "{machine} limit is {limit} {unit_txt}"),
                    ("Maintenance system", "Round so far: {done_n} of {total} pumps logged")],
    "close_round": [("Maintenance system", "Pumps not logged yet: {skipped_names}")],
    "record_goods_receipt": [("Business system", "Invoice {invoice_no} says {invoiced_qty} {unit} of {item}"),
                             ("Business system", "Purchase order {po}")],
    "request_lockout_permit": [("Safety system", "{machine} must be locked at: {required_names}")],
    "record_lock": [("Safety system", "{machine} lockout list: {required_names}"),
                    ("Safety system", "Already locked: {locks_on_names}")],
    "remove_lock": [("Safety system", "Locks on {machine}: {locks_on_names}")],
    "verify_zero_energy": [("Safety system", "Locked: {locks_on_names}. Not locked: {missing_names}")],
    "request_restart": [("Safety system", "Locks still on {machine}: {locks_on_names}")],
    "request_confined_entry": [("Safety system", "{space}: safe oxygen {oxygen_min} to {oxygen_max} %, hydrogen sulphide up to {h2s_max} ppm")],
    "confined_check_in": [("Safety system", "{space} entry permit open")],
    "confined_exit": [("Safety system", "{space} entry permit open")],
    "create_work_order": [("Production system", "{machine} is {status}"),
                          ("Maintenance system", "Same fault on this machine in the last 60 days: {repeat_n}")],
    "reserve_spares": [("Stores", "{free} {item} free in stores")],
    "move_job": [("Business system", "Order {order_no}: {qty_left} {part}s due {due}, on {from_machine}"),
                 ("Production system", "{to_machine} is {target_status}")],
    "request_line_pick": [("Production system", "{station} has {line_qty} {item}, refill below {line_min}"),
                          ("Stores", "{stores_free} {item} free in stores")],
    "confirm_line_delivery": [("Warehouse system", "Open pick: {qty} {item} for {pick_station}")],
    "file_warranty_claim": [("Warranty portal", "{part} {serial}: warranty ends {warranty_ends}")],
}


# ======================================================= Office: a sales order by voice

WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
WEEKDAY_WORDS = {"somvar": 0, "mangalvar": 1, "budhvar": 2, "guruvar": 3, "shukravar": 4, "shanivar": 5, "ravivar": 6}


def delivery_date(spoken: str, now: datetime):
    """'Friday', 'tomorrow', 'kal', '11 December', '2026-12-11' -> a date (a weekday is its next one after today)."""
    s = norm(spoken).replace(",", "")
    today = now.date()
    if s in ("today", "aaj"):
        return today
    if s in ("tomorrow", "kal"):
        return today + timedelta(days=1)
    for word in s.split():
        day = WEEKDAYS.index(word) if word in WEEKDAYS else WEEKDAY_WORDS.get(word)
        if day is not None:
            return today + timedelta(days=(day - today.weekday() - 1) % 7 + 1)
    for fmt in ("%Y %m %d", "%d %B", "%d %b", "%B %d", "%b %d", "%d %B %Y", "%d %b %Y"):
        try:
            d = datetime.strptime(s.title() if "%Y %m" not in fmt else s, fmt).date()
            return d if "%Y" in fmt else d.replace(year=today.year if d.replace(year=today.year) >= today else today.year + 1)
        except ValueError:
            continue
    return None


def rupees(x: float) -> str:
    """62560 -> '62,560' (Indian grouping: 1,25,000)."""
    n = round(x)
    head, tail = str(n)[:-3], str(n)[-3:]
    groups = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    return ",".join([g for g in [head, *groups] if g] + [tail])


class BookSalesOrder(BaseModel):
    customer: str = Field(description="Customer as spoken, e.g. 'Sharma Motors'.")
    item: str = Field(description="What they are ordering, e.g. 'housing cover'.")
    qty: int = Field(description="How many, e.g. 200.")
    delivery: str = Field(description="Delivery day or date as said, e.g. 'Friday', 'tomorrow', '11 December'.")
    discount_pct: float = Field(default=0.0, description="Discount in percent if one was said, e.g. 8 for '8 percent'. 0 means list price.")


@register("book_sales_order", BookSalesOrder, "Book a customer's sales order: customer, item, quantity, delivery date and any discount. A discount above 5 % needs the sales manager.")
class _BookSalesOrder:
    @staticmethod
    def facts(d, plant, speaker, now):
        cust, prod = plant.resolve_customer(d.customer), plant.resolve_product(d.item)
        p = plant.products.get(prod or "", {})
        due = delivery_date(d.delivery, now)
        if due is None:
            raise Unresolved(f"I didn't catch the delivery date '{d.delivery}'. Which day should it go?")
        rate = float(p.get("price", 0))
        gross = rate * d.qty
        net = gross * (1 - d.discount_pct / 100)
        mine = [o for o in plant.find("sales_orders", customer=cust) if o.get("status") == "booked"] if cust else []
        return {"customer_known": cust is not None, "customer": cust or d.customer, "item_known": prod is not None,
                "item": prod or d.item, "unit": p.get("unit", "piece"), "rate": rate, "rate_txt": rupees(rate),
                "gross": gross, "net": net, "gross_txt": rupees(gross), "net_txt": rupees(net),
                "discount_txt": f"{d.discount_pct:g}", "delivery_date": due.isoformat(),
                "delivery_day": f"{due.strftime('%A')} {due.day} {due.strftime('%B')}", "days_ahead": (due - now.date()).days,
                "made_on": p.get("made_on", ""), "open_orders": len(mine),
                "customer_txt": f"{cust}, a customer, {len(mine)} open orders before this one" if cust else f"no customer called '{d.customer}'",
                "item_txt": f"{prod} at {rupees(rate)} rupees a {p.get('unit', 'piece')}; this order {rupees(gross)} rupees before discount"
                            if prod else f"no item called '{d.item}' on the price list"}

    @staticmethod
    def read_back(d, f):
        off = f", {f['discount_txt']} percent off" if d.discount_pct else ""
        return (f"Sales order for {f['customer']}: {d.qty} {f['item']}s at {f['rate_txt']} rupees{off}, "
                f"{f['net_txt']} rupees in all, delivery {f['delivery_day']}. Correct?")

    @staticmethod
    def commit(d, f, tx):
        so = tx.plant.next_id("SO")
        tx.write("sales_orders", so, {"customer": f["customer"], "item": f["item"], "qty": d.qty, "unit": f["unit"], "rate": f["rate"],
                                      "discount_pct": d.discount_pct, "net": f["net"], "delivery_date": f["delivery_date"],
                                      "status": "booked", "booked_by": tx.speaker, "approved_by": tx.approver,
                                      "at": tx.now.isoformat(timespec="seconds")}, "book sales order")
        ok = f" {tx.name(tx.approver)} approved the {f['discount_txt']} percent discount." if tx.approver else ""
        return f"Sales order {so} booked for {f['customer']}: {d.qty} {f['item']}s, delivery {f['delivery_day']}, {f['net_txt']} rupees.{ok}"


LOOKUPS["book_sales_order"] = [("Business system", "Customer: {customer_txt}"),
                               ("Business system", "Price list: {item_txt}"),
                               ("Plant rules", "Delivery {delivery_day}, {days_ahead} days from today")]
