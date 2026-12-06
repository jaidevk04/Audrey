"""Demo step 4, the breakdown: a failed part, its warranty, the maker's visit, a spare and the downtime.

What each committed gateway entry becomes in ERPNext (nothing is written before the plant rules commit it):

  create_work_order    Downtime Entry on the workstation (M4 / M6), stop reason "Machine malfunction",
                       still open: ``to_time`` is one minute after ``from_time`` (ERPNext needs an end) and
                       the remarks say "Open", until the restart is approved
  request_restart      closes that Downtime Entry: ``to_time`` = when the machine was accepted back
  reserve_spares       Material Request (Material Issue) for the part, from Stores - AM, submitted
  file_warranty_claim  in warranty: Warranty Claim against the Serial No (status Open) and a Maintenance Visit
                       (Breakdown) booked with the maker's engineer for the time the workflow chose, plus the
                       spare's Material Request. Out of warranty: the rule routes it to the maintenance manager and
                       nothing is written until they approve; then only the paid visit and the spare, no claim.

Why a Downtime Entry and not an Asset Repair: the machines are Workstations already (names.WORKSTATIONS), and an
Asset Repair needs each machine as a fixed Asset with a category, accounts and depreciation. Downtime Entry links
straight to the Workstation and carries exactly the stop and start times the work order has.
Why a Material Request and not a Stock Reservation Entry: in v16 a reservation must point at a Sales Order, Work
Order or similar voucher; a maintenance spare has none. A submitted Material Issue request is what stores acts on.

ERPNext's maintenance doctypes are written for a seller servicing its customers' machines, so Warranty Claim and
Maintenance Visit need a Customer: the plant itself is that customer (``PLANT_CUSTOMER``), and the maker's
engineer is a Sales Person (``service_person``). The claim's text names the maker it is filed with.

Warranty dates: when the link is connected, the warranty rule decides on the Serial No's ``warranty_expiry_date``
in ERPNext (someone may have corrected it there); the plant seed is the fallback.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta

from .. import names as N
from ..client import ErpError
from ..link import on_entry, seed_step
from ..seed import ensure, ensure_by

PLANT_CUSTOMER = "Audrey Motors Plant"
SERVICE_PEOPLE = {"Servotek": "Servotek service engineer"}   # maker -> its engineer, as an ERPNext Sales Person
REPORTERS = ["kumar", "ravi"]                                # people who report breakdowns: Employees for Downtime Entry


def is_open(downtime: dict) -> bool:
    """A Downtime Entry this module opened and the restart has not yet closed. ERPNext insists on an end time,
    so an open one looks like a one-minute stop; the " Open: " remark is what says it is still running."""
    return " Open: " in (downtime.get("remarks") or "")


def _dt(ts: str | datetime) -> str:
    """ERPNext Datetime: '2026-12-06 10:00:00'."""
    t = datetime.fromisoformat(ts) if isinstance(ts, str) else ts
    return t.strftime("%Y-%m-%d %H:%M:%S")


def _record(ctx, table: str) -> tuple[str, dict] | None:
    """The row this entry wrote to a plant table (first receipt for it)."""
    for r in ctx.entry.receipts:
        if r["table"] == table:
            row = ctx.plant.get(table, r["key"])
            if row is not None:
                return r["key"], row
    return None


def _minutes(n) -> str:
    return f"{n} minute{'' if n == 1 else 's'}"


def _person_name(ctx, pid: str | None) -> str:
    return ctx.plant.people.get(pid or "", {}).get("name", pid or "someone")


def employee(erp, name: str) -> str:
    """The Employee for a plant person (by first name); a reporter without one is logged as the first seeded reporter."""
    for who in (name, *[p.capitalize() for p in REPORTERS]):
        hit = erp.first("Employee", [["first_name", "=", who], ["company", "=", N.COMPANY]])
        if hit:
            return hit["name"]
    raise ErpError(404, "No Employee for the breakdown reporter: run scripts/erp_seed.py")


def _seed_employee(erp, name: str) -> None:
    ensure_by(erp, "Employee", [["first_name", "=", name], ["company", "=", N.COMPANY]], {
        "first_name": name, "gender": "Prefer not to say", "date_of_birth": "1990-01-01", "date_of_joining": "2020-01-01",
        "status": "Active", "company": N.COMPANY})


def service_person(erp, maker: str) -> str:
    name = SERVICE_PEOPLE.get(maker, f"{maker} service engineer")
    ensure(erp, "Sales Person", name, {"sales_person_name": name, "parent_sales_person": "Sales Team", "is_group": 0})
    return name


# --------------------------------------------------------------------------- breakdown and restart
@on_entry("create_work_order", "committed")
def downtime(ctx):
    hit = _record(ctx, "work_orders")
    if not hit:
        return []
    wo, row = hit
    ws = N.WORKSTATIONS.get(row["machine_id"])
    if not ws:   # pumps and other machines that are not ERPNext workstations
        return []
    opened = datetime.fromisoformat(row["opened_at"])
    start = _dt(opened)
    who = _person_name(ctx, ctx.entry.speaker)
    replaced = _replay_of(ctx, ws, start)
    doc = ctx.erp.create("Downtime Entry", {
        "workstation": ws, "operator": employee(ctx.erp, who),
        "from_time": start, "to_time": _dt(opened + timedelta(minutes=1)),   # ERPNext wants an end; the restart sets the real one
        "stop_reason": "Machine malfunction",
        "remarks": f"Work order {wo}: {row['problem']}. Open: reported by {who} through Audrey."
                   + (" Replaces the entry an earlier run of this story wrote for the same stop." if replaced else "")})
    return [ctx.ref(doc, f"{ws} down: {row['problem']}")]


def _replay_of(ctx, ws: str, start: str) -> list[str]:
    """Stories run on story time, so playing one again the same day reports the same stop at the same minute, and ERPNext
    refuses overlapping downtime on a workstation. Such an earlier entry (Audrey's own, same workstation, same start,
    not from this run) records a plant state the reset has erased: it is replaced, never one a person wrote."""
    mine = {d["name"] for docs in ctx.link.docs.values() for d in docs if d["doctype"] == "Downtime Entry"}
    old = ctx.erp.list("Downtime Entry", [["workstation", "=", ws], ["from_time", "=", start], ["owner", "=", ctx.link.user],
                                          ["remarks", "like", "Work order %"]], ["name"])
    gone = [o["name"] for o in old if o["name"] not in mine]
    for name in gone:
        ctx.erp.delete("Downtime Entry", name)
    return gone


@on_entry("request_restart", "committed")
def downtime_closed(ctx):
    out = []
    for r in ctx.entry.receipts:
        if r["table"] != "work_orders":
            continue
        row = ctx.plant.get("work_orders", r["key"]) or {}
        if row.get("status") != "closed":
            continue
        # the Downtime Entry this run wrote when the work order was opened (work order numbers repeat across runs)
        opened_by = {x["entry_id"] for x in ctx.plant.receipts if x["table"] == "work_orders" and x["key"] == r["key"]
                     and x["action"] == "open work order"}
        dts = [d for eid in opened_by for d in ctx.link.docs.get(eid, []) if d["doctype"] == "Downtime Entry"]
        if not dts:
            continue
        doc = ctx.erp.get("Downtime Entry", dts[-1]["name"])
        remarks = (doc.get("remarks") or "").replace(" Open: ", " ", 1)
        doc = ctx.erp.update("Downtime Entry", doc["name"], {
            "to_time": _dt(row["closed_at"]),
            "remarks": f"{remarks} Back in service, accepted by {_person_name(ctx, ctx.entry.approver)}; "
                       f"{_minutes(row.get('downtime_minutes'))} down."})
        out.append(ctx.ref(doc, f"{doc['workstation']} back: {_minutes(row.get('downtime_minutes'))} down"))
    return out


# --------------------------------------------------------------------------- spares
def _material_request(ctx, item: str, qty: int, machine_id: str) -> dict:
    it = N.ITEMS[item]
    today = ctx.gw.clock().date().isoformat()
    ws = N.WORKSTATIONS.get(machine_id, machine_id)
    doc = ctx.erp.create("Material Request", {
        "material_request_type": "Material Issue", "company": N.COMPANY, "transaction_date": today, "schedule_date": today,
        "set_warehouse": N.STORES,
        "items": [{"item_code": it["item_code"], "qty": qty, "uom": it["uom"], "stock_uom": it["uom"], "conversion_factor": 1,
                   "schedule_date": today, "warehouse": N.STORES,
                   "description": f"Spare {it['item_name']} held for {ws}, asked by {_person_name(ctx, ctx.entry.speaker)}"}],
    }, submit=True)
    return ctx.ref(doc, f"{qty} {it['item_name']} held in stores for {ws}")


@on_entry("reserve_spares", "committed")
def spare(ctx):
    hit = _record(ctx, "reservations")
    if not hit or hit[1]["item"] not in N.ITEMS:
        return []
    row = hit[1]
    return [_material_request(ctx, row["item"], row["qty"], row["for"])]


# --------------------------------------------------------------------------- warranty
@on_entry("file_warranty_claim", "committed")
def warranty(ctx):
    f = ctx.entry.fields
    visit = _record(ctx, "service_visits")
    claim = _record(ctx, "warranty_claims")
    if not visit:
        return []
    v = visit[1]
    part = (claim[1]["part"] if claim else None) or f.get("part", "")
    item = N.ITEMS.get(part)
    ws = N.WORKSTATIONS.get(v["machine_id"], v["machine_id"])
    who = _person_name(ctx, ctx.entry.speaker)
    when = datetime.fromisoformat(v["at"])
    out: list[dict] = []
    wc = None
    if claim:
        c = claim[1]
        ends = ctx.erp.value("Serial No", [["name", "=", c["serial"]]], "warranty_expiry_date")
        wc = ctx.erp.create("Warranty Claim", {
            "status": "Open", "complaint_date": datetime.fromisoformat(c["at"]).date().isoformat(), "customer": PLANT_CUSTOMER,
            "company": N.COMPANY, "serial_no": c["serial"], "item_code": item["item_code"] if item else None,
            "warranty_amc_status": "Under Warranty", "warranty_expiry_date": ends,
            "complaint": f"<p>{c['part'].capitalize()} {c['serial']} on {ws}: {c['fault']}. Reported by {who} at the machine. "
                         f"Claim {claim[0]} filed with {c['maker']} under warranty.</p>",
            "description": f"Fitted to {ws}", "complaint_raised_by": who, "from_company": c["maker"]})
        out.append(ctx.ref(wc, f"Warranty claim with {c['maker']}: {c['part']} {c['serial']}, {c['fault']}"))
    paid = "paid visit, out of warranty, approved by " + _person_name(ctx, v.get("approved_by")) if v.get("paid") else "under warranty"
    mv = ctx.erp.create("Maintenance Visit", {
        "customer": PLANT_CUSTOMER, "company": N.COMPANY, "mntc_date": when.date().isoformat(), "mntc_time": when.strftime("%H:%M:%S"),
        "maintenance_type": "Breakdown", "completion_status": "Partially Completed",
        "purposes": [{"item_code": item["item_code"] if item else None, "serial_no": v["serial"],
                      "service_person": service_person(ctx.erp, v["maker"]),
                      "description": f"<p>{part.capitalize()} {v['serial']} on {ws}: {f.get('fault', 'failed')}. {v['maker']} engineer, {paid}.</p>",
                      "work_done": f"Booked by Audrey for {when:%d %b %Y %H:%M}; engineer to inspect and replace.",
                      **({"prevdoc_doctype": "Warranty Claim", "prevdoc_docname": wc["name"]} if wc else {})}]})
    out.append(ctx.ref(mv, f"{v['maker']} engineer booked {when:%d %b %H:%M} ({'paid' if v.get('paid') else 'warranty'})"))
    held = _record(ctx, "reservations")
    if held and held[1]["item"] in N.ITEMS:
        out.append(_material_request(ctx, held[1]["item"], held[1]["qty"], held[1]["for"]))
    return out


# --------------------------------------------------------------------------- live warranty dates
def _with_erp_dates(plant_facts):
    """Wrap the warranty facts: when the link is connected, the Serial No in ERPNext says when the warranty ends."""
    def facts(d, plant, speaker, now):
        f = plant_facts(d, plant, speaker, now)
        link = getattr(plant, "erp_link", None)
        if not (f["part_known"] and link and link.user):
            return f
        try:
            ends = link.erp.value("Serial No", [["name", "=", f["serial"]]], "warranty_expiry_date")
        except Exception:  # noqa: BLE001 - ERPNext slow or down: the plant's own date stands
            return f
        if ends:
            end = date.fromisoformat(str(ends)[:10])
            f.update(warranty_ends=end.isoformat(), in_warranty=now.date() <= end, days_out=max(0, (now.date() - end).days),
                     warranty_from="ERPNext")
        return f
    facts.erp_wrapped = True
    return facts


def _install() -> None:
    from ...workflows import WORKFLOWS
    wf = WORKFLOWS["file_warranty_claim"]
    if not getattr(wf.facts, "erp_wrapped", False):
        wf.facts = _with_erp_dates(wf.facts)


_install()


# --------------------------------------------------------------------------- seed
@seed_step(order=50)
def seed(erp) -> None:
    ensure(erp, "Customer", PLANT_CUSTOMER, {"customer_name": PLANT_CUSTOMER, "customer_type": "Company",
                                             "customer_group": "Commercial", "territory": "India"})
    for maker in SERVICE_PEOPLE:
        service_person(erp, maker)
    for pid in REPORTERS:
        _seed_employee(erp, pid.capitalize())


__all__ = ["PLANT_CUSTOMER", "SERVICE_PEOPLE", "employee", "service_person"]
