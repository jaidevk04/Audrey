"""Demo step 5: ERPNext speaks first.

Someone in the office corrects M8 bolt stock in ERPNext (a Stock Reconciliation or a Stock
Entry) and leaves Station 3 below its refill level. Nobody tells the floor. Audrey sees the
change within one poll (``ErpLink.poll_once``, every 2 s) and:

1. copies the new count into the plant model's ``line_stock``, so her rules and the Line 2
   panel see the same number as ERPNext, and says so on an ``erp`` event (status ``change``:
   the ERPNext document, who made it, the count before and after, the plant receipt);
2. asks for the refill herself, as an ordinary ``request_line_pick`` entry spoken by
   ``WATCHER`` (Audrey). The plant rules still decide: an open pick or a stores shortage
   stops it, as it would stop Sunita;
3. tells Sunita (the station) and Raju (the forklift, from the pick's own notice), as
   ``notify`` events and, outside a Recorded story, as Audrey ``utterance`` events.

Only after the gateway commits the pick is the Material Request written (``on_entry``), and
when Raju reports the delivery the matching Material Transfer is written against it, which
fulfils the request. This module never writes ERPNext from the change handler itself.

Why ``Bin``: in ERPNext v16 a submitted Stock Reconciliation or Stock Entry updates the
item's Bin row for that warehouse (``actual_qty``, ``modified``, ``modified_by`` = the person
who submitted). The Stock Ledger Entry is written too, but Bin carries the current quantity,
so one row says everything; the voucher behind it is read from the latest ledger entry.

Several Audrey servers may poll the same ERPNext: each mirrors the count into its own plant,
but a Material Request raised for a given ERPNext document is found again (by its title)
rather than raised twice.
"""

from __future__ import annotations

import copy
from datetime import date
from pathlib import Path

import yaml

from .. import names as N
from ..link import ErpLink, on_change, on_entry

PLANT_YAML = Path(__file__).resolve().parents[4] / "config" / "plant.yaml"
CODES = {it["item_code"]: plant for plant, it in N.ITEMS.items()}   # ERPNext item -> plant word
_TRIGGERS: dict[tuple[int, str], dict] = {}   # (gateway, entry id) -> the ERPNext document that set off this pick


def watched_items() -> set[str]:
    """ERPNext item codes kept line-side at some Line 2 station (config/plant.yaml line_stations)."""
    seed = yaml.safe_load(PLANT_YAML.read_text())
    return {N.item_code(item) for st in seed.get("line_stations", {}).values() for item in st["items"]}


def _station_for(plant, item: str) -> str | None:
    return next((sid for sid, row in plant.table("line_stock").items() if item in row["items"]), None)


def who_made(plant, erp_user: str | None) -> str:
    """'lakshmi@plant.local' -> 'Lakshmi'; 'Administrator' -> 'Administrator'; nothing -> 'someone in the office'."""
    pid = N.person(erp_user)
    if pid and pid in plant.people:
        return plant.people[pid]["name"]
    return erp_user or "someone in the office"


# ---------------------------------------------------------------- the plant side
def stock_changed(gw, item_code: str, qty: float, by: str | None, doc: dict | None, *, speak: bool = True) -> dict:
    """ERPNext says line-side stock of ``item_code`` is now ``qty``. Runs on the gateway's loop.

    Mirrors it into ``line_stock``, and on a drop below the refill level raises the pick and tells
    the people concerned. Returns what happened, for tests and the story step."""
    plant = gw.plant
    item = CODES.get(item_code)
    sid = _station_for(plant, item) if item else None
    if not sid:
        return {"changed": False}
    line = plant.get("line_stock", sid)
    slot = line["items"][item]
    before, qty = slot["qty"], int(qty)
    if qty == before:          # the same count seen again (a second poller, a repost): nothing to do
        return {"changed": False}
    items = copy.deepcopy(line["items"])
    items[item]["qty"] = qty
    what = f"{doc['doctype']} {doc['name']}" if doc else "ERPNext"
    receipt = plant.patch("line_stock", sid, {"items": items}, entry_id="erp", action=f"count from {what}")
    from ...gateway import record_words
    name, unit, minimum = who_made(plant, by), slot.get("unit", "piece"), slot.get("min", 0)
    gw.emit("erp", status="change", ok=True, step="stock_watch", source="ERPNext", by=by, by_name=name,
            docs=[doc] if doc else [], item=item, item_code=item_code, warehouse=N.LINE_SIDE, station_id=sid,
            station=line["name"], before=before, qty=qty, min=minimum, receipt=receipt["receipt_id"],
            records=[record_words(receipt, plant)],
            what=f"{name} changed {item} at {line['name']} in ERPNext: {before} to {qty} ({what}).")
    out = {"changed": True, "station_id": sid, "before": before, "qty": qty, "dropped": qty < before and qty < minimum}
    if not out["dropped"]:
        return out
    if any(p["station_id"] == sid and p["item"] == item for p in plant.find("picks", status="open")):
        return {**out, "alerted": False}   # a refill is already on its way: once per drop, not every count
    out["alerted"] = True
    raise_refill(gw, sid, item, doc, by_name=name, before=before, qty=qty, minimum=minimum, unit=unit, speak=speak, out=out)
    return out


def raise_refill(gw, sid: str, item: str, doc: dict | None, *, by_name: str, before: int, qty: int, minimum: int,
                 unit: str, speak: bool, out: dict) -> None:
    from ...gateway import WATCHER
    plant = gw.plant
    station = plant.get("line_stock", sid)["name"]
    mark = len(gw.events)
    e = gw.propose(WATCHER, "request_line_pick", {"station": station, "item": item})
    if not isinstance(e, dict) and doc:
        _TRIGGERS[(id(gw), e.id)] = doc
    if not isinstance(e, dict) and e.status == "read_back":
        e = gw.confirm(WATCHER, e.id)
    status = e["status"] if isinstance(e, dict) else e.status
    out.update(entry_id=None if isinstance(e, dict) else e.id, status=status)
    plural = f"{item}s" if unit == "piece" and not item.endswith("s") else item
    heard = f"{by_name} corrected {station} in ERPNext: {qty} {plural} left, below the refill level of {minimum}."
    if status == "committed":
        pick = next(r["key"] for r in e.receipts if r["table"] == "picks")
        told = f"{heard} I have asked stores for a refill, pick {pick}; Raju is bringing it."
    else:
        told = f"{heard} I could not raise the refill: {e['say'] if isinstance(e, dict) else e.say}"
    entry_id = out.get("entry_id")
    for pid, p in plant.people.items():
        if p.get("station") == sid:
            gw.notify_person(pid, told, entry_id)
    if speak:   # outside a Recorded story nobody plays the beats, so Audrey's lines go out here
        for ev in gw.events[mark:]:
            if ev["type"] == "notify" and ev.get("role") in (None, "forklift_driver"):
                for person in ev["to"]:
                    gw.emit("utterance", speaker=person, who="audrey", text=ev["message"], english=ev["message"],
                            mode="erp", notice=True, first=True, audio=None)


# ---------------------------------------------------------------- ERPNext -> Audrey
WATCHED = watched_items()


@on_change("Bin", fields=["item_code", "warehouse", "actual_qty"], filters=[["warehouse", "=", N.LINE_SIDE]])
def line_stock_changed(ctx, row: dict) -> None:
    """Someone other than Audrey moved line-side stock in ERPNext."""
    if row.get("item_code") not in WATCHED:
        return
    doc = voucher(ctx.erp, row["item_code"], row["warehouse"])
    ctx.gateway(lambda gw: stock_changed(gw, row["item_code"], row["actual_qty"], row.get("modified_by"), doc))


def voucher(erp, item_code: str, warehouse: str) -> dict | None:
    """The document behind the latest stock movement, as a ref ({doctype, name, url, what})."""
    rows = erp.list("Stock Ledger Entry", [["item_code", "=", item_code], ["warehouse", "=", warehouse], ["is_cancelled", "=", 0]],
                    ["voucher_type", "voucher_no", "qty_after_transaction", "creation"], order_by="creation desc", limit=1)
    sle = rows[0] if rows else None
    if not sle or not sle.get("voucher_no"):
        return None
    return erp.ref({"doctype": sle["voucher_type"], "name": sle["voucher_no"], "docstatus": 1},
                   f"Stock changed in ERPNext: {item_code} {sle.get('qty_after_transaction')} at {warehouse}")


# ---------------------------------------------------------------- Audrey -> ERPNext (after the gateway commits)
def _pick(entry, plant) -> dict | None:
    key = next((r["key"] for r in entry.receipts if r["table"] == "picks"), None)
    return {"id": key, **plant.get("picks", key)} if key else None


@on_entry("request_line_pick", "committed")
def material_request(ctx) -> list[dict]:
    """A committed line pick is a Material Request in ERPNext: transfer from stores to line-side."""
    pick = _pick(ctx.entry, ctx.plant)
    item = N.ITEMS[pick["item"]]
    station = ctx.plant.get("line_stock", pick["station_id"])["name"]
    trigger = _TRIGGERS.pop((id(ctx.gw), ctx.entry.id), None)
    who = "Audrey, from ERPNext stock" if ctx.entry.speaker == "audrey" else ctx.plant.people[ctx.entry.speaker]["name"]
    title = f"Line pick {pick['id']}: {pick['qty']} {item['item_name']} to {station}"
    if trigger:
        title += f" (after {trigger['name']})"
        again = ctx.erp.first("Material Request", [["title", "like", f"%(after {trigger['name']})%"], ["docstatus", "=", 1]],
                              ["name", "docstatus"])
        if again:   # another Audrey server saw the same change first
            return [ctx.ref({"doctype": "Material Request", **again}, f"Refill already requested in ERPNext: {title}")]
    today = date.today().isoformat()
    doc = ctx.erp.create("Material Request", {
        "material_request_type": "Material Transfer", "company": N.COMPANY, "title": title[:140],
        "transaction_date": today, "schedule_date": today, "set_from_warehouse": N.STORES, "set_warehouse": N.LINE_SIDE,
        "terms": f"Raised by Audrey for {who} ({ctx.entry.id}), after the plant rules allowed it.",
        "items": [{"item_code": item["item_code"], "qty": pick["qty"], "uom": item["uom"], "from_warehouse": N.STORES,
                   "warehouse": N.LINE_SIDE, "schedule_date": today}],
    }, submit=True)
    return [ctx.ref(doc, f"Refill requested: {pick['qty']} {pick['item']} from stores to {station}")]


@on_entry("confirm_line_delivery", "committed")
def material_transfer(ctx) -> list[dict]:
    """Raju dropped the pallet at the right station: move the stock in ERPNext against the Material Request."""
    pick = _pick(ctx.entry, ctx.plant)
    item = N.ITEMS[pick["item"]]
    station = ctx.plant.get("line_stock", pick["station_id"])["name"]
    raised = next((r["entry_id"] for r in ctx.plant.receipts if r["table"] == "picks" and r["key"] == pick["id"]
                   and r["action"] == "raise line pick"), None)
    mr = next((d for d in ctx.link.docs.get(raised, []) if d["doctype"] == "Material Request"), None)
    row = {"item_code": item["item_code"], "qty": pick["qty"], "uom": item["uom"], "s_warehouse": N.STORES, "t_warehouse": N.LINE_SIDE}
    if mr:
        line = (ctx.erp.get("Material Request", mr["name"]).get("items") or [{}])[0]
        row.update(material_request=mr["name"], **({"material_request_item": line["name"]} if line.get("name") else {}))
    who = ctx.plant.people.get(ctx.entry.speaker, {}).get("name", ctx.entry.speaker)
    se = ctx.erp.create("Stock Entry", {
        "stock_entry_type": "Material Transfer", "company": N.COMPANY, "from_warehouse": N.STORES, "to_warehouse": N.LINE_SIDE,
        "remarks": f"Line pick {pick['id']} delivered to {station} by {who} ({ctx.entry.id})", "items": [row],
    }, submit=True)
    out = [ctx.ref(se, f"{pick['qty']} {pick['item']} moved from stores to {station}")]
    if mr:
        status = ctx.erp.get("Material Request", mr["name"]).get("status", "")
        out.append({**mr, "what": f"Refill request fulfilled ({status or 'Transferred'})"})
    return out


# ---------------------------------------------------------------- the Recorded story step
def _link_of(gw) -> ErpLink | None:
    return next((fn.__self__ for fn in gw.listeners if isinstance(getattr(fn, "__self__", None), ErpLink)), None)


def office_step(gw, step: dict) -> dict:
    """A story step ``{office: lakshmi, stock: {station, item, qty}}``: someone in the office corrects a count in ERPNext.

    With ERPNext connected the Stock Reconciliation is really made (with Audrey's API key, so the poller
    ignores it and nothing happens twice; its remarks name the person), then handled as the poller would.
    Without ERPNext (tests, no key) the plant side runs on its own, as if ERPNext had reported it."""
    s = step["stock"]
    sid = gw.plant.resolve_station(s["station"])
    item = gw.plant.resolve_item(s["item"])
    code = N.item_code(item)
    by = N.user(step["office"])
    doc = None
    lk = _link_of(gw)
    if lk and lk.user:
        rate = N.ITEMS[item]["rate"]
        reco = lk.erp.create("Stock Reconciliation", {
            "company": N.COMPANY, "purpose": "Stock Reconciliation",
            "remarks": f"Count corrected by {who_made(gw.plant, by)} (Recorded story, entered with Audrey's key)",
            "items": [{"item_code": code, "warehouse": N.LINE_SIDE, "qty": s["qty"], "valuation_rate": rate}],
        }, submit=True)
        doc = lk.erp.ref(reco, f"{item} at {gw.plant.get('line_stock', sid)['name']} counted {s['qty']}")
    return stock_changed(gw, code, s["qty"], by, doc, speak=False)
