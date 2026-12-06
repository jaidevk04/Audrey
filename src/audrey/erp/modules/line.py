"""Demo step 3 · Line 1: checklist readings and held bikes become ERPNext quality records.

What the gateway decided, and only that, is written:

* a torque reading the plant rules accepted (``record_step`` committed with a value) becomes a
  submitted **Quality Inspection**, status Accepted, against the Brakes **Job Card** of the Line 1
  build order, for that bike's **Serial No**;
* a torque reading the plant rules refused as out of range (``record_step`` blocked by
  ``torque-too-low`` / ``torque-too-high``) becomes a submitted Quality Inspection, status Rejected:
  the reading was taken and failed, which is a quality fact even though nothing went on the bike's record;
* a bike Audrey held (``release_bike`` blocked, a hold written by the ``release-steps-missing`` rule)
  becomes an open **Non Conformance** under the "Line 1 station checklist" Quality Procedure;
* when the missed step is done and the bike released, that Non Conformance is set Resolved with what
  was fixed, by whom and where the bike went. Undoing the release opens it again.

Why these doctypes (ERPNext v16): Quality Inspection's ``reference_type`` allows Purchase Receipt,
Purchase Invoice, Subcontracting Receipt, Delivery Note, Sales Invoice, Stock Entry and Job Card; an
in-process check on the line belongs to a Job Card (inspection type "In Process"). The seed makes the
Job Cards by submitting one Work Order for the four bikes, whose BOM routes through the five Line 1
stations. A hold is not a measurement, so it is a Non Conformance (Open / Resolved), not a fake reading.
"""

from __future__ import annotations

from datetime import date, datetime

from .. import names as N
from ..link import Ctx, on_entry, seed_step
from ..seed import PLANT, ensure, ensure_by

BIKES = sorted(PLANT["bike_line"]["bikes"])               # "1040".."1043": Serial Nos of CM-110
BIKE_ITEM = N.item_code("motorcycle")
STATIONS = PLANT["bike_line"]["stations"]                  # L1-S1..L1-S5
BRAKES = "L1-S3"
TORQUE_STEP = next(s for s in STATIONS[BRAKES]["steps"] if s.get("value"))
TORQUE = TORQUE_STEP["value"]                              # {unit: N·m, min: 6, max: 8}

PARAMETER = "Rear cable anchor bolt torque"
TEMPLATE = "L1 Brakes check"
PROCEDURE = "Line 1 station checklist"
BUILD_ORDER = "Audrey Line 1 build: bikes " + ", ".join(BIKES)   # Work Order remark, to find it again
RAW = [("m8 bolt", 12)]                                   # what one bike takes from stores (enough for a BOM)
TORQUE_RULES = {"torque-too-low", "torque-too-high"}
HOLD_RULE = "release-steps-missing"


def station_name(sid: str) -> str:
    return STATIONS[sid]["name"]


# ------------------------------------------------------------------ seed
@seed_step(order=40)
def quality_masters(erp) -> None:
    """The torque parameter and its 6 to 8 N·m range on the Brakes template, and the Line 1 procedure."""
    ensure(erp, "Quality Inspection Parameter", PARAMETER,
           {"parameter": PARAMETER, "description": f"{TORQUE_STEP['instruction']} ({TORQUE['unit']})"})
    ensure(erp, "Quality Inspection Template", TEMPLATE, {
        "quality_inspection_template_name": TEMPLATE,
        "item_quality_inspection_parameter": [{"specification": PARAMETER, "numeric": 1,
                                               "min_value": TORQUE["min"], "max_value": TORQUE["max"]}]})
    ensure(erp, "Quality Procedure", PROCEDURE, {
        "quality_procedure_name": PROCEDURE,
        "processes": [{"process_description": f"{station_name(sid)}: " + "; ".join(s["name"] for s in st["steps"])}
                      for sid, st in STATIONS.items()]})


@seed_step(order=41)
def line_people(erp) -> None:
    """ERPNext logins for the Line 1 fitters and the team leader, so an inspection names who did it."""
    for pid, p in PLANT["people"].items():
        if p.get("station", "").startswith("L1-") or p["role"] == "line_team_leader":
            ensure(erp, "User", N.user(pid), {"email": N.user(pid), "first_name": p["name"], "user_type": "System User",
                                              "send_welcome_email": 0,
                                              "roles": [{"role": "Manufacturing User"}, {"role": "Quality Manager"}]})


@seed_step(order=42)
def routing(erp) -> None:
    """One Operation per Line 1 station (Brakes carries the torque template), and the CM-110 BOM through them.

    A BOM with operations needs ERPNext's "Enable Operations & Job Cards" switch (off on a new site). Turning
    it on changes nothing for BOMs and Work Orders without operations."""
    if not erp.get("Manufacturing Settings", "Manufacturing Settings").get("enable_operations_and_job_cards"):
        erp.update("Manufacturing Settings", "Manufacturing Settings", {"enable_operations_and_job_cards": 1})
    for sid in STATIONS:
        ws = N.WORKSTATIONS[sid]
        doc = {"name": ws, "workstation": ws, "description": f"Line 1 station {sid}: {station_name(sid)}"}
        if sid == BRAKES:
            doc["quality_inspection_template"] = TEMPLATE
        ensure(erp, "Operation", ws, doc)
    ensure_by(erp, "BOM", [["item", "=", BIKE_ITEM], ["is_default", "=", 1], ["docstatus", "=", 1]], {
        "item": BIKE_ITEM, "company": N.COMPANY, "quantity": 1, "is_active": 1, "is_default": 1,
        "with_operations": 1, "rm_cost_as_per": "Valuation Rate",
        "items": [{"item_code": N.item_code(p), "qty": q, "uom": N.ITEMS[p]["uom"]} for p, q in RAW],
        "operations": [{"operation": N.WORKSTATIONS[sid], "workstation": N.WORKSTATIONS[sid], "time_in_mins": 6}
                       for sid in STATIONS]}, submit=True)


@seed_step(order=43)
def bikes(erp) -> None:
    """Serial No 1040..1043 (CM-110), and a submitted Work Order for them, which makes one Job Card per station."""
    for b in BIKES:
        ensure(erp, "Serial No", b, {"serial_no": b, "item_code": BIKE_ITEM, "company": N.COMPANY,
                                     "description": f"Commuter motorcycle on Line 1, now at {station_name(PLANT['bike_line']['bikes'][b]['station'])}"})
    bom = erp.get("BOM", erp.first("BOM", [["item", "=", BIKE_ITEM], ["is_default", "=", 1], ["docstatus", "=", 1]])["name"])
    ensure_by(erp, "Work Order", [["description", "=", BUILD_ORDER], ["docstatus", "=", 1]], {
        "production_item": BIKE_ITEM, "bom_no": bom["name"], "company": N.COMPANY, "qty": len(BIKES),
        "description": BUILD_ORDER, "planned_start_date": f"{date.today().isoformat()} 08:00:00",
        "wip_warehouse": N.WIP, "fg_warehouse": N.FINISHED, "source_warehouse": N.STORES,
        # the desk copies the BOM's routing in the browser; through the API it is given here
        "operations": [{"operation": o["operation"], "workstation": o["workstation"], "time_in_mins": o["time_in_mins"],
                        "bom": bom["name"], "sequence_id": i + 1, "bom_operation": o.get("name")}
                       for i, o in enumerate(bom["operations"])]}, submit=True)
    if not job_card(erp, BRAKES):
        raise RuntimeError("the Line 1 Work Order has no Brakes Job Card")


def work_order(erp) -> str | None:
    hit = erp.first("Work Order", [["description", "=", BUILD_ORDER], ["docstatus", "=", 1]])
    return hit["name"] if hit else None


def job_card(erp, sid: str) -> str | None:
    """The Job Card of the Line 1 build order at one station."""
    wo = work_order(erp)
    hit = wo and erp.first("Job Card", [["work_order", "=", wo], ["operation", "=", N.WORKSTATIONS[sid]],
                                        ["docstatus", "!=", 2]])
    return hit["name"] if hit else None


# ------------------------------------------------------------------ gateway -> ERPNext
def _inspector(erp, person: str) -> str:
    u = N.user(person)
    return u if erp.exists("User", u) else N.API_USER


def _inspection(ctx: Ctx, bike: str, value: float, accepted: bool, why: str) -> dict:
    e = ctx.entry
    name = ctx.gateway(lambda gw: gw._name(e.speaker))
    jc = job_card(ctx.erp, BRAKES)
    if not jc:
        raise RuntimeError("no Brakes Job Card in ERPNext: run scripts/erp_seed.py")
    status = "Accepted" if accepted else "Rejected"
    doc = ctx.erp.create("Quality Inspection", {
        "inspection_type": "In Process", "reference_type": "Job Card", "reference_name": jc, "company": N.COMPANY,
        "item_code": BIKE_ITEM, "item_serial_no": bike, "sample_size": 1, "report_date": date.today().isoformat(),
        "quality_inspection_template": TEMPLATE, "inspected_by": _inspector(ctx.erp, e.speaker), "status": status,
        "manual_inspection": 1,
        "readings": [{"specification": PARAMETER, "numeric": 1, "min_value": TORQUE["min"], "max_value": TORQUE["max"],
                      "reading_1": f"{value:g}", "status": status, "manual_inspection": 1}],
        "remarks": f"Said by {name} at {station_name(BRAKES)} ({e.id}). {why}"}, submit=True)
    return ctx.ref(doc, f"Bike {bike}: anchor bolt torque {value:g} {TORQUE['unit']}, {status.lower()} "
                        f"(range {TORQUE['min']:g} to {TORQUE['max']:g})")


def _rows(ctx: Ctx, table: str, action: str | None = None) -> list[dict]:
    """The plant rows the gateway wrote for this entry, as they are now."""
    keys = [r["key"] for r in ctx.entry.receipts if r["table"] == table and (action is None or r["action"] == action)]
    return ctx.gateway(lambda gw: [{**gw.plant.get(table, k), "key": k} for k in keys if gw.plant.get(table, k)])


@on_entry("record_step", "committed")
def reading_accepted(ctx: Ctx) -> list[dict]:
    return [_inspection(ctx, r["bike"], float(r["value"]), True, "Within range: recorded on the bike.")
            for r in _rows(ctx, "bike_readings")]


@on_entry("record_step", "blocked")
def reading_rejected(ctx: Ctx) -> list[dict]:
    e = ctx.entry
    if not TORQUE_RULES & set(e.rules_fired) or e.fields.get("value") is None:
        return []
    from ...workflows import _bike_ctx
    bike = ctx.gateway(lambda gw: _bike_ctx(gw.plant, e.speaker, e.fields.get("station", ""), e.fields.get("bike", ""))["bike"])
    return [_inspection(ctx, bike, float(e.fields["value"]), False, f"Refused by the plant rule: {e.say}")]


def _nc_subject(bike: str) -> str:
    return f"Bike {bike} held"


@on_entry("release_bike", "blocked")
def bike_held(ctx: Ctx) -> list[dict]:
    e = ctx.entry
    if HOLD_RULE not in e.rules_fired:
        return []
    out = []
    for h in _rows(ctx, "holds", "hold bike"):
        name = ctx.gateway(lambda gw: gw._name(e.speaker))
        doc = ctx.erp.create("Non Conformance", {
            "subject": f"{_nc_subject(h['bike'])} at {h['station']}: {h['first_missing']} not recorded",
            "procedure": PROCEDURE, "status": "Open", "process_owner": name, "full_name": name,
            "details": f"<p>{name} asked to send bike {h['bike']} on. Still to record at {h['station']}: {h['missing']}.</p>"
                       f"<p>The plant rule kept the bike at the station ({h['key']}, {e.id}, {h['at']}).</p>"})
        out.append(ctx.ref(doc, f"Bike {h['bike']} held at {h['station']}: {h['first_missing']} not recorded"))
    return out


def _hold_nc(ctx: Ctx, hold_id: str) -> dict | None:
    """The Non Conformance written when this hold was raised; by subject when that entry is not in memory (server restarted)."""
    held_by = ctx.gateway(lambda gw: [x.id for x in gw.entries.values()
                                      if any(r["table"] == "holds" and r["key"] == hold_id and r["action"] == "hold bike"
                                             for r in x.receipts)])
    for eid in held_by:
        for d in ctx.link.docs.get(eid, []):
            if d["doctype"] == "Non Conformance":
                return d
    return None


def _open_nc(erp, bike: str) -> dict | None:
    return erp.first("Non Conformance", [["subject", "like", f"{_nc_subject(bike)} %"], ["status", "=", "Open"]],
                     ["name", "subject"])


@on_entry("release_bike", "committed")
def bike_released(ctx: Ctx) -> list[dict]:
    e = ctx.entry
    out = []
    for h in _rows(ctx, "holds", "close hold"):
        nc = _hold_nc(ctx, h["key"]) or _open_nc(ctx.erp, h["bike"])
        if not nc:
            continue
        name = ctx.gateway(lambda gw: gw._name(e.speaker))
        moved = ctx.gateway(lambda gw: gw.plant.get("bikes", h["bike"])["station"])
        to = station_name(moved) if moved in STATIONS else "finished goods"
        at = datetime.now().strftime("%H:%M")
        doc = ctx.erp.update("Non Conformance", nc["name"], {
            "status": "Resolved",
            "corrective_action": f"<p>{h['missing'][:1].upper()}{h['missing'][1:]} done and recorded at {h['station']} by {name}. "
                                 f"Bike {h['bike']} released to {to} at {at} ({e.id}).</p>",
            "preventive_action": "<p>Audrey holds a bike at its station until every checklist step there is on record.</p>"})
        out.append(ctx.ref({**doc, "doctype": "Non Conformance"},
                           f"Hold on bike {h['bike']} resolved: fixed at {h['station']}, released to {to}"))
    return out


@on_entry("release_bike", "undone")
def release_undone(ctx: Ctx) -> list[dict]:
    """The release was undone: the bike is held again, so its Non Conformance opens again."""
    out = []
    for d in ctx.docs:
        if d["doctype"] == "Non Conformance":
            doc = ctx.erp.update("Non Conformance", d["name"], {"status": "Open"})
            out.append(ctx.ref({**doc, "doctype": "Non Conformance"}, f"Reopened: {d['what']}"))
    return out
