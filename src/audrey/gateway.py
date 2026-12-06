"""Checks before saving. The only path into the plant systems.

    draft -> read back -> confirmed -> (approval) -> committed -> final
                |                          |               |
          "no, 4471" -> new draft   rejected/expired   "undo that" within 60 s
                                    -> nothing written  -> compensating write

Gemini fills a typed draft through a tool call. This module decides, with fixed
rules, whether that draft may be saved, who must approve it, and what is said back.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable

import celpy
import yaml
from pydantic import BaseModel, Field, ValidationError

from .plant import Plant
from .workflows import LOOKUPS, WORKFLOWS, Tx, Unresolved

POLICY_PATH = Path(__file__).resolve().parents[2] / "config" / "policy.yaml"
APPROVAL_EXPIRY = timedelta(minutes=15)
# Audrey herself, when a request comes from her own watching (a stock drop seen in ERPNext), not from a person.
# Her entries still go through the same checks; she is not a plant person, so she never approves anything.
WATCHER = "audrey"

# Plain words for the pages. Events carry these so a browser never has to guess what an id means.
SYSTEM_WORDS = {"MES": "Production system", "CMMS": "Maintenance system", "ERP": "Business system", "EHS": "Safety system",
                "QMS": "Quality system", "Stores": "Stores", "WMS": "Warehouse system", "Warranty portal": "Warranty portal"}
ACTION_WORDS = {
    "record_step": "Record a checklist step", "release_bike": "Send the bike on", "log_reading": "Log a reading",
    "close_round": "Close the round", "record_goods_receipt": "Record a delivery", "request_lockout_permit": "Ask for a lockout permit",
    "record_lock": "Record a lock", "remove_lock": "Take a lock off", "verify_zero_energy": "Report the try-start",
    "request_restart": "Ask to restart", "request_confined_entry": "Ask to enter the tank", "confined_check_in": "Check in from the tank",
    "confined_exit": "Report leaving the tank", "create_work_order": "Report a breakdown", "reserve_spares": "Reserve a spare",
    "move_job": "Move a production order", "file_warranty_claim": "Report a failed part", "request_line_pick": "Ask for parts at the line",
    "confirm_line_delivery": "Report a delivery to the line",
}
FIELD_WORDS = {"machine": "machine", "energy_point": "lock point", "step": "step", "value": "reading", "invoice_no": "invoice",
               "received_qty": "counted", "damaged_qty": "damaged", "parameter": "measured", "oxygen_pct": "oxygen %",
               "h2s_ppm": "H2S ppm", "space_id": "space", "problem": "problem", "order": "order", "to_machine": "move to",
               "item": "part", "qty": "quantity", "note": "note", "station": "station", "bike": "bike", "fault": "fault", "part": "part"}
THING_WORDS = {"bikes": "bike", "holds": "bike", "work_orders": "work order", "lockout_permits": "lockout permit",
               "entry_permits": "entry permit", "goods_receipts": "goods receipt", "discrepancy_notes": "shortage note",
               "stock": "stock of", "readings": "reading", "inspection_rounds": "inspection round", "warranty_claims": "warranty claim",
               "service_visits": "service visit", "reservations": "reservation", "line_stock": "line stock", "picks": "pick",
               "orders": "order", "reviews": "root-cause review", "bike_readings": "torque reading", "machines": ""}
# the office (sales desk)
ACTION_WORDS.update(book_sales_order="Book a sales order")
FIELD_WORDS.update(customer="customer", delivery="delivery", discount_pct="discount %")
THING_WORDS.update(sales_orders="sales order")


def sentences(text: str) -> str:
    """Capitalise each sentence: rule and read-back messages often start with a part name ('hydraulic valve 2 locked')."""
    import re
    return re.sub(r"(^|[.?!]\s+)([a-z])", lambda m: m.group(1) + m.group(2).upper(), text)


def record_words(r: dict, plant) -> dict:
    """A write receipt in plain words: {'system': 'Quality system', 'what': 'Hold bike: bike 1041'}."""
    key = r["key"]
    if r["table"] == "machines":
        key = plant.get("machines", key)["name"] if plant.get("machines", key) else key
    if r["table"] in ("readings", "bike_readings", "picks", "reservations", "line_stock"):
        key = ""
    if r["table"] == "holds":
        key = (plant.get("holds", r["key"]) or {}).get("bike", "")
    obj = " ".join(x for x in [THING_WORDS.get(r["table"], r["table"].replace("_", " ")), key] if x)
    return {"system": SYSTEM_WORDS.get(r["system"], r["system"]), "what": f"{r['action'][0].upper()}{r['action'][1:]}" + (f": {obj}" if obj else "")}


class _Safe(dict):
    def __missing__(self, key):
        return "{" + key + "}"


class Policy:
    def __init__(self, path: Path | str = POLICY_PATH):
        doc = yaml.safe_load(Path(path).read_text())
        self.version: str = doc["version"]
        self.undo_seconds: int = doc.get("undo_seconds", 60)
        self.tiers: dict[str, dict] = doc["tiers"]
        env = celpy.Environment()
        self.rules: list[dict] = []
        for rule in doc["rules"]:
            if rule["kind"] not in WORKFLOWS:
                raise ValueError(f"policy rule {rule['id']}: unknown kind {rule['kind']}")
            self.rules.append({**rule, "_program": env.program(env.compile(rule["when"]))})
        missing = set(WORKFLOWS) - set(self.tiers)
        if missing:
            raise ValueError(f"policy has no risk tier for: {sorted(missing)}")

    def rule_count(self, kind: str) -> int:
        return sum(1 for r in self.rules if r["kind"] == kind)

    def evaluate(self, kind: str, draft: dict, facts: dict) -> list[dict]:
        """Rules that fire for this draft, each with its message filled in."""
        activation = {"d": celpy.json_to_cel(draft), "f": celpy.json_to_cel(facts)}
        fired = []
        for rule in self.rules:
            if rule["kind"] != kind:
                continue
            try:
                result = rule["_program"].evaluate(activation)
                hit = bool(result) if isinstance(result, (bool, celpy.celtypes.BoolType)) else None
            except Exception:  # noqa: BLE001 - a rule that cannot be evaluated must not pass silently
                hit = None
            if hit is None:  # fail closed
                fired.append({"id": rule["id"], "effect": "block", "notify": [], "safety": False,
                              "message": f"I could not check rule {rule['id']}, so nothing was saved."})
            elif hit:
                fired.append({
                    "id": rule["id"],
                    "effect": rule["effect"],
                    "approver": rule.get("approver"),
                    "notify": rule.get("notify", []),
                    "on_block": rule.get("on_block"),
                    "safety": bool(rule.get("safety")),
                    "message": rule["message"].format_map(_Safe({**draft, **facts})),
                })
        return fired


class Entry(BaseModel):
    id: str
    kind: str
    version: int = 1
    supersedes: str | None = None
    speaker: str
    fields: dict
    tier: int
    status: str  # read_back | blocked | pending_approval | committed | rejected | expired | undone | superseded | cancelled
    say: str = ""  # what Audrey should say now, in English; the voice model translates
    warnings: list[str] = Field(default_factory=list)
    rules_fired: list[str] = Field(default_factory=list)
    approver_role: str | None = None
    approver: str | None = None
    receipts: list[dict] = Field(default_factory=list)
    policy_version: str = ""
    created_at: datetime
    committed_at: datetime | None = None
    pending_at: datetime | None = None
    safety_stop: bool = False       # refused by a rule marked safety: Audrey cuts in
    idempotency_key: str | None = None


class Gateway:
    def __init__(self, plant: Plant | None = None, policy: Policy | None = None,
                 event_log: Path | str | None = None, clock: Callable[[], datetime] = datetime.now):
        self.plant = plant or Plant()
        self.policy = policy or Policy()
        self.clock = clock
        self.entries: dict[str, Entry] = {}
        self.events: list[dict] = []
        self.last_heard: dict[str, str] = {}   # speaker -> the last thing they said, for the "Heard" step
        self.last_seen: dict[str, dict] = {}   # speaker -> what their camera shows now, for the "Seen" step
        self.shown: dict[str, list[dict]] = {}  # speaker -> every picture shown since their last request
        self.listeners: list[Callable[[dict], None]] = []
        self._by_key: dict[str, str] = {}
        self._log = Path(event_log) if event_log else None
        if self._log:
            self._log.parent.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------ event store
    def emit(self, type_: str, **data: Any) -> dict:
        """Append-only. Nothing here is ever edited; corrections add events."""
        event = {"seq": len(self.events) + 1, "at": self.clock().isoformat(timespec="milliseconds"), "type": type_, **data}
        if type_ == "utterance" and data.get("who") == "worker" and data.get("speaker"):
            self.last_heard[data["speaker"]] = data.get("text", "")
        self.events.append(event)
        if self._log:
            with self._log.open("a") as fh:
                fh.write(json.dumps(event, default=str) + "\n")
        for listener in list(self.listeners):
            listener(event)
        return event

    # ----------------------------------------------------------------- camera
    def camera(self, speaker: str, source: str, shot_id: str | None = None) -> None:
        """A worker's phone camera turned on, off, or pointed at something else (live.py, once per change).
        Recorded so the Timeline can show what Audrey saw; what she reads from it is still read back and checked."""
        from .camera import by_id
        if source == "off":
            self.last_seen.pop(speaker, None)
            self.emit("camera", speaker=speaker, source="off")
            return
        shot = by_id(shot_id) if source == "sim" and shot_id else None
        seen = {"source": source, "shot": shot["id"] if shot else None,
                "what": shot["title"] if shot else "their phone camera", "shows": shot["shows"] if shot else None,
                "at": self.clock().isoformat(timespec="seconds")}
        self.last_seen[speaker] = seen
        self.shown.setdefault(speaker, []).append({k: v for k, v in seen.items() if k != "at"})
        self.emit("camera", speaker=speaker, **{k: v for k, v in seen.items() if k != "at"})

    def _shown_since(self, speaker: str) -> list[dict]:
        """Every picture shown since the speaker's last request (the invoice, then the crushed boxes), or what the camera
        shows now if they kept it on; the list starts again after each request."""
        shown = self.shown.pop(speaker, [])
        now = self.seen(speaker)
        return shown or ([now] if now else [])

    def seen(self, speaker: str) -> dict | None:
        """What the speaker's camera shows now, if it is on."""
        s = self.last_seen.get(speaker)
        return {k: v for k, v in s.items() if k != "at"} if s else None

    def notify_role(self, role: str, message: str, entry_id: str | None = None) -> None:
        people = self.plant.people_with_role(role)
        self.emit("notify", role=role, to=people, message=message, entry_id=entry_id)

    def notify_person(self, person: str, message: str, entry_id: str | None = None) -> None:
        self.emit("notify", role=None, to=[person], message=message, entry_id=entry_id)

    def _entry_event(self, e: Entry) -> None:
        self.emit("entry", entry=e.model_dump(mode="json", exclude={"receipts"}), receipts=len(e.receipts))

    # ----------------------------------------------------------------- checks
    def _check(self, kind: str, fields: dict, speaker: str, announce: str | None = None):
        """Validate the draft, look up facts and run the plant rules.

        With announce=<entry id>, each stage is also emitted as an event (understood, lookup, rules),
        so a page can show what Audrey did with a sentence as it happens."""
        wf = WORKFLOWS[kind]
        draft = wf.model.model_validate(fields)
        if announce:
            shown = [[FIELD_WORDS.get(k, k.replace("_", " ")), v] for k, v in draft.model_dump().items() if v not in (None, "", 0) or k in ("value", "damaged_qty", "h2s_ppm")]
            shown = [[k, v] for k, v in shown if v is not None and v != ""]
            self.emit("understood", entry_id=announce, speaker=speaker, heard=self.last_heard.pop(speaker, None), seen=self.seen(speaker), seen_all=self._shown_since(speaker),
                      action=ACTION_WORDS.get(kind, kind.replace("_", " ")), fields=shown)
        facts = wf.facts(draft, self.plant, speaker, self.clock())
        if announce:
            items = []
            for system, template in LOOKUPS.get(kind, []):
                text = template.format_map(_Safe(facts))
                if "{" not in text and text.strip():
                    items.append({"system": system, "found": text})
            if items:
                self.emit("lookup", entry_id=announce, speaker=speaker, items=items)
        fired = self.policy.evaluate(kind, draft.model_dump(), facts)
        if announce:
            self._rules_event(announce, speaker, kind, fired)
        return wf, draft, facts, fired

    def _rules_event(self, entry_id: str, speaker: str, kind: str, fired: list[dict]) -> None:
        blocks = [r for r in fired if r["effect"] == "block"]
        needs = [r for r in fired if r["effect"] == "require_approval"]
        n = self.policy.rule_count(kind)
        # every rule looked at for this kind of request, and what each one that fired did
        trace = {"rules": [r["id"] for r in self.policy.rules if r["kind"] == kind],
                 "fired": [{"id": r["id"], "effect": r["effect"], "message": r["message"]} for r in fired]}
        if blocks:
            self.emit("rules", entry_id=entry_id, speaker=speaker, passed=False, safety=any(r["safety"] for r in blocks),
                      rule=blocks[0]["id"], reason=blocks[0]["message"], checked=n, **trace)
        else:
            reason = needs[0]["message"] if needs else f"No plant rule stopped it ({n} rule{'s' if n != 1 else ''} checked)."
            self.emit("rules", entry_id=entry_id, speaker=speaker, passed=True, safety=False, needs_approval=bool(needs),
                      rule=needs[0]["id"] if needs else None, reason=reason, checked=n, **trace)

    def _block(self, e: Entry, fired: list[dict], ctx: tuple | None = None) -> Entry:
        blocks = [r for r in fired if r["effect"] == "block"]
        e.status = "blocked"
        e.say = sentences(blocks[0]["message"])
        e.rules_fired = [r["id"] for r in fired]
        e.safety_stop = any(r.get("safety") for r in blocks)
        # A refusal writes nothing the worker asked for. A rule may still record that it held
        # something (on_block: hold), e.g. a bike kept at its station until a missed step is done.
        if ctx and any(r.get("on_block") == "hold" for r in blocks) and ctx[0].hold:
            wf, draft, facts = ctx
            tx = Tx(self.plant, e.id, e.speaker, None, self.clock())
            wf.hold(draft, facts, tx)
            e.receipts = tx.receipts
            self._written(e)
            self._deliver(tx, e.id)
        for role in {role for r in blocks for role in r["notify"]}:
            self.notify_role(role, f"Blocked for {self._name(e.speaker)}: {e.say}", e.id)
        self._entry_event(e)
        return e

    def _written(self, e: Entry) -> None:
        if e.receipts:
            self.emit("written", entry_id=e.id, speaker=e.speaker, records=[record_words(r, self.plant) for r in e.receipts])

    def _deliver(self, tx: Tx, entry_id: str) -> None:
        for target, message in tx.notices:  # "@person" goes to one person, anything else to a role
            if target.startswith("@"):
                self.notify_person(target[1:], message, entry_id)
            else:
                self.notify_role(target, message, entry_id)

    def _name(self, person: str | None) -> str:
        if person == WATCHER:
            return "Audrey"
        return self.plant.people.get(person or "", {}).get("name", person or "someone")

    # ------------------------------------------------------------------ draft
    def propose(self, speaker: str, kind: str, fields: dict, *, idempotency_key: str | None = None,
                supersedes: Entry | None = None) -> Entry | dict:
        if speaker not in self.plant.people and speaker != WATCHER:
            return {"status": "invalid", "say": "I don't know who is speaking. Scan your badge first."}
        if kind not in WORKFLOWS:
            return {"status": "invalid", "say": f"Unknown action '{kind}'."}
        if idempotency_key and idempotency_key in self._by_key:  # network retry: same entry, no second draft
            return self.entries[self._by_key[idempotency_key]]
        eid = f"E-{len(self.entries) + 1:04d}"
        try:
            wf, draft, facts, fired = self._check(kind, fields, speaker, announce=eid)
        except ValidationError as err:
            missing = ", ".join(".".join(map(str, i["loc"])) + f" ({i['msg']})" for i in err.errors())
            self.emit("rules", entry_id=None, speaker=speaker, passed=False, safety=False, rule="incomplete",
                      reason="Something was missing, so Audrey asked again. Nothing was saved.", checked=0)
            return {"status": "invalid", "say": f"Ask the worker for: {missing}", "saved": False}
        except Unresolved as err:
            self.emit("rules", entry_id=None, speaker=speaker, passed=False, safety=False, rule="unclear",
                      reason=str(err), checked=0)
            return {"status": "invalid", "say": str(err), "saved": False}

        cfg = self.policy.tiers[kind]
        e = Entry(
            id=eid,
            kind=kind,
            version=(supersedes.version + 1) if supersedes else 1,
            supersedes=supersedes.id if supersedes else None,
            speaker=speaker,
            fields=draft.model_dump(),
            tier=cfg["tier"],
            status="read_back",
            policy_version=self.policy.version,
            created_at=self.clock(),
            idempotency_key=idempotency_key,
        )
        self.entries[e.id] = e
        if idempotency_key:
            self._by_key[idempotency_key] = e.id
        if any(r["effect"] == "block" for r in fired):
            return self._block(e, fired, (wf, draft, facts))

        e.rules_fired = [r["id"] for r in fired]
        e.warnings = [r["message"] for r in fired if r["effect"] in ("warn", "require_approval")]
        approvals = [r for r in fired if r["effect"] == "require_approval"]
        if e.tier == 3 or approvals:
            e.approver_role = (approvals[0]["approver"] if approvals else None) or cfg.get("approver")
        e.say = sentences(" ".join([wf.read_back(draft, facts), *e.warnings]))
        if cfg.get("readback") == "after" and not e.approver_role:
            # Quick tier-1 records (a checklist step said at the station) are saved at once and read
            # back afterwards; "undo that" within the undo window is the correction path.
            return self._commit(e, wf, draft, facts)
        self._entry_event(e)
        return e

    def revise(self, speaker: str, entry_id: str, changes: dict) -> Entry | dict:
        """'Nahi, 4471' -> a new draft version. The old one is kept, marked superseded."""
        old = self.entries.get(entry_id)
        if not old or old.speaker != speaker or old.status not in ("read_back", "blocked"):
            return {"status": "invalid", "say": "There is no open draft to correct."}
        old.status = "superseded"
        self._entry_event(old)
        return self.propose(speaker, old.kind, {**old.fields, **changes}, supersedes=old)

    def cancel(self, speaker: str, entry_id: str) -> Entry | dict:
        e = self.entries.get(entry_id)
        if not e or e.speaker != speaker or e.status not in ("read_back", "pending_approval"):
            return {"status": "invalid", "say": "There is nothing open to cancel."}
        e.status, e.say = "cancelled", "Cancelled. Nothing was saved."
        self._entry_event(e)
        return e

    # ---------------------------------------------------------------- confirm
    def confirm(self, speaker: str, entry_id: str) -> Entry | dict:
        e = self.entries.get(entry_id)
        if not e or e.speaker != speaker:
            return {"status": "invalid", "say": "I have no draft with that ID for you."}
        if e.status != "read_back":  # repeated confirm after a retry: report, do not redo
            return e
        self.emit("confirmed", entry_id=e.id, speaker=speaker, heard=self.last_heard.pop(speaker, None))
        wf, draft, facts, fired = self._check(e.kind, e.fields, e.speaker)
        if any(r["effect"] == "block" for r in fired):  # the plant changed between read-back and yes
            self._rules_event(e.id, e.speaker, e.kind, fired)
            return self._block(e, fired, (wf, draft, facts))
        if e.approver_role:
            e.status = "pending_approval"
            e.pending_at = self.clock()
            role = e.approver_role.replace("_", " ")
            e.say = f"Sent to the {role} for approval. Nothing is saved yet; I will tell you when they answer."
            self.notify_role(e.approver_role, f"{self._name(e.speaker)} asks: {wf.read_back(draft, facts)} {' '.join(e.warnings)}".strip(), e.id)
            self._entry_event(e)
            return e
        return self._commit(e, wf, draft, facts)

    def _commit(self, e: Entry, wf, draft, facts) -> Entry:
        now = self.clock()
        tx = Tx(self.plant, e.id, e.speaker, e.approver, now)
        e.say = sentences(wf.commit(draft, facts, tx))
        e.receipts, e.status, e.committed_at = tx.receipts, "committed", now
        self._written(e)
        self._deliver(tx, e.id)
        for role in self.policy.tiers[e.kind].get("notify", []):
            self.notify_role(role, f"{self._name(e.speaker)}: {e.say}", e.id)
        self._entry_event(e)
        return e

    # --------------------------------------------------------------- approval
    def decide(self, approver: str, entry_id: str, approve: bool, note: str = "") -> Entry:
        e = self.entries.get(entry_id)
        if not e or e.status != "pending_approval":
            raise ValueError("Nothing is waiting for approval under that ID.")
        person = self.plant.people.get(approver)
        if not person or person["role"] != e.approver_role:
            raise PermissionError(f"Only a {e.approver_role.replace('_', ' ')} can decide this.")
        if approver == e.speaker:  # separation of duties
            raise PermissionError("Nobody approves their own request.")
        e.approver = approver
        waited = (self.clock() - e.pending_at).total_seconds() if e.pending_at else None
        self.emit("decided", entry_id=e.id, speaker=e.speaker, approver=approver, approve=approve,
                  waited_seconds=round(waited) if waited is not None else None)
        if not approve:
            e.status = "rejected"
            e.say = f"{self._name(approver)} said no{': ' + note if note else ''}. Nothing was saved."
            self._entry_event(e)
        else:
            wf, draft, facts, fired = self._check(e.kind, e.fields, e.speaker)
            if any(r["effect"] == "block" for r in fired):  # the plant changed while we waited
                self._rules_event(e.id, e.speaker, e.kind, fired)
                self._block(e, fired, (wf, draft, facts))
            else:
                self._commit(e, wf, draft, facts)
        self.notify_person(e.speaker, e.say, e.id)
        return e

    # ------------------------------------------------------------------- undo
    def undo(self, speaker: str, entry_id: str | None = None) -> Entry | dict:
        """'Undo that': compensating writes, within the undo window, tiers 1 and 2 only."""
        now = self.clock()
        mine = [x for x in self.entries.values() if x.speaker == speaker and x.status == "committed"]
        e = self.entries.get(entry_id) if entry_id else (max(mine, key=lambda x: x.committed_at) if mine else None)
        if not e or e.speaker != speaker or e.status != "committed":
            return {"status": "invalid", "say": "There is nothing of yours to undo."}
        if e.approver:
            return {"status": "invalid", "say": f"That was approved by {self._name(e.approver)}; only they can reverse it."}
        if (now - e.committed_at).total_seconds() > self.policy.undo_seconds:
            return {"status": "invalid", "say": f"That was saved more than {self.policy.undo_seconds} seconds ago. Ask your supervisor to correct it."}
        touched = {(r["table"], r["key"]) for r in e.receipts}
        last = e.receipts[-1]["receipt_id"] if e.receipts else ""
        if any((r["table"], r["key"]) in touched and r["entry_id"] != e.id and r["receipt_id"] > last for r in self.plant.receipts):
            return {"status": "invalid", "say": "Something else has changed that record since. Ask your supervisor to correct it."}
        for receipt in reversed(e.receipts):
            self.plant.restore(receipt, entry_id=e.id)
        e.status, e.say = "undone", "Undone. That entry has been reversed."
        self._entry_event(e)
        return e

    # ---------------------------------------------------------------- watcher
    def watch(self) -> None:
        """Fixed-rule checks that run on a timer: missed check-ins and stale approvals."""
        now = self.clock()
        for permit in self.plant.find("entry_permits", status="open"):
            due = datetime.fromisoformat(permit["next_check_in"])
            minutes_late = (now - due).total_seconds() / 60
            stage = 2 if minutes_late >= 2 else 1 if minutes_late >= 0 else 0
            if stage <= permit.get("missed", 0):
                continue
            self.plant.patch("entry_permits", permit["id"], {"missed": stage}, entry_id="watcher", action="missed check-in")
            space = self.plant.spaces[permit["space_id"]]["name"]
            who = self._name(permit["entrant"])
            if stage == 1:
                self.notify_person(permit["entrant"], f"Check-in time, {who}. All OK?")
            else:
                self.notify_person(permit["entrant"], f"{who}, no check-in. Respond now.")
                self.notify_role("safety_officer", f"Rescue alert: {who} has missed the check-in in {space}. Last contact {permit.get('last_check_in', permit['entered_at'])[11:16]}.")
        for e in self.entries.values():
            if e.status == "pending_approval" and now - e.created_at > APPROVAL_EXPIRY:
                e.status, e.say = "expired", "Nobody approved in time. Nothing was saved."
                self._entry_event(e)
                self.notify_person(e.speaker, e.say, e.id)

    def pending_approvals(self) -> list[Entry]:
        return [e for e in self.entries.values() if e.status == "pending_approval"]
