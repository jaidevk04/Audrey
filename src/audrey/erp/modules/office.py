"""Demo steps 1 and 6, the office: a sales order by voice, and the MD asking why an order will be late.

Step 1 (``book_sales_order``): the gateway's rules decide; ERPNext only ever gets what they allowed.

  pending_approval   a draft Sales Order (docstatus 0), so ERPNext shows the order waiting for the sales manager
  committed          that draft submitted (or, with no approval needed, a Sales Order created and submitted)
  rejected, expired, cancelled
                     the draft deleted: nothing the manager did not allow stays in ERPNext
  undone             the link's default: the submitted order cancelled

Step 6 (``get_context`` topic ``order_delay``): read-only. ``order_delay(gw, speaker, ref)`` reads the live ERPNext
records behind one customer's open Sales Order and says, fact by fact, what stands in its way, each with a desk link:
the order itself, finished stock of its item, receipts and purchase orders for the part it needs
(``products.<item>.needs`` in config/plant.yaml), and downtime entries and warranty claims on the machine that makes it
(``made_on``). Other demo steps write those documents; this reads whatever exists and says plainly what was not found.
Nothing is written.
"""

from __future__ import annotations

import time
from datetime import date, datetime

from .. import names as N
from ..client import ErpError
from ..link import Ctx, ErpLink, on_entry

KIND = "book_sales_order"
SELLING = "Standard Selling"
REVERSE_ITEMS = {v["item_code"]: k for k, v in N.ITEMS.items()}


# ================================================================ step 1: the sales order

def _facts(ctx: Ctx) -> dict:
    """The facts the gateway's rules were given for this entry (customer and item resolved, delivery date worked out)."""
    from ...workflows import WORKFLOWS
    wf, e = WORKFLOWS[KIND], ctx.entry
    return wf.facts(wf.model.model_validate(e.fields), ctx.plant, e.speaker, e.created_at)


def _order_doc(ctx: Ctx, f: dict) -> dict:
    e, it = ctx.entry, N.ITEMS[f["item"]]
    on = e.created_at.date().isoformat()
    doc = {"customer": f["customer"], "company": N.COMPANY, "order_type": "Sales", "transaction_date": on,
           "delivery_date": f["delivery_date"], "selling_price_list": SELLING, "set_warehouse": N.FINISHED,
           "items": [{"item_code": it["item_code"], "qty": e.fields["qty"], "rate": f["rate"], "uom": it["uom"],
                      "delivery_date": f["delivery_date"], "warehouse": N.FINISHED}]}
    if e.fields.get("discount_pct"):
        doc.update(apply_discount_on="Net Total", additional_discount_percentage=e.fields["discount_pct"])
    return doc


def _what(f: dict, qty: int, extra: str = "") -> str:
    return f"{qty} {f['item']}s for {f['customer']}, delivery {f['delivery_day']}{extra}"


def _draft(ctx: Ctx) -> dict | None:
    return next((d for d in ctx.docs if d["doctype"] == "Sales Order" and d.get("docstatus") == 0), None)


@on_entry(KIND, "pending_approval")
def order_waiting(ctx: Ctx) -> list[dict]:
    """The order waits for the sales manager: ERPNext shows it as a draft, not yet an order."""
    f = _facts(ctx)
    doc = ctx.erp.create("Sales Order", _order_doc(ctx, f))
    role = (ctx.entry.approver_role or "approver").replace("_", " ")
    off = f", {f['discount_txt']} % off"
    return [ctx.ref(doc, f"Draft: {_what(f, ctx.entry.fields['qty'], off)}, waiting for the {role}")]


@on_entry(KIND, "committed")
def order_booked(ctx: Ctx) -> list[dict]:
    """Booked: submit the waiting draft (as the manager approved it), or create and submit the order."""
    f, e = _facts(ctx), ctx.entry
    draft = _draft(ctx)
    if draft:
        doc = ctx.erp.submit("Sales Order", draft["name"])
    else:
        doc = ctx.erp.create("Sales Order", _order_doc(ctx, f), submit=True)
    ok = f", {f['discount_txt']} % off approved by {ctx.plant.people.get(e.approver, {}).get('name', e.approver)}" if e.approver else ""
    return [ctx.ref(doc, f"Sales Order: {_what(f, e.fields['qty'], ok)}")]


def _drop_draft(ctx: Ctx) -> list[dict]:
    draft = _draft(ctx)
    if not draft:
        return []
    ctx.erp.delete("Sales Order", draft["name"])
    return [{**draft, "what": f"Draft removed ({ctx.status.replace('_', ' ')}): {draft['what'].removeprefix('Draft: ')}", "docstatus": 2}]


# (not "blocked": most refusals happen before any draft exists, and each handler run is reported as an erp event)
for _status in ("rejected", "expired", "cancelled"):
    on_entry(KIND, _status)(_drop_draft)


# ================================================================ step 6: why will the order be late?

def erp_for(gw) -> object | None:
    """The connected ERPNext client the server attached to this gateway, or None."""
    for listener in gw.listeners:
        lk = getattr(listener, "__self__", None)
        if isinstance(lk, ErpLink) and lk.gw is gw:
            return lk.erp if lk.user else None
    return None


def _day(d: str | date | None) -> str:
    if not d:
        return "no date"
    d = date.fromisoformat(str(d)[:10])
    return f"{d.strftime('%A')} {d.day} {d.strftime('%B')}"


def _num(x) -> str:
    return f"{float(x or 0):g}"


class _Facts:
    def __init__(self, erp):
        self.erp, self.items, self.refs = erp, [], []

    def add(self, system: str, found: str, doc: dict | None = None, doctype: str = "", what: str = "") -> None:
        item = {"system": system, "found": found}
        if doc:
            ref = self.erp.ref({"doctype": doctype or doc["doctype"], "name": doc["name"], "docstatus": doc.get("docstatus", 0)}, what or found)
            item.update(url=ref["url"], doctype=ref["doctype"], name=ref["name"])
            self.refs.append(ref)
        self.items.append(item)


def _recent(erp, doctype: str, n: int = 15) -> list[dict]:
    """The newest submitted documents of a doctype, in full (child rows included)."""
    rows = erp.list(doctype, [["docstatus", "=", 1]], ["name", "modified"], order_by="modified desc", limit=n)
    return [erp.get(doctype, r["name"]) for r in rows]


def _find_order(erp, plant, ref: str) -> tuple[dict | None, str, dict | None]:
    """(open submitted Sales Order, customer name, a draft waiting for approval) for 'Sharma' or a Sales Order name."""
    ref = (ref or "").strip()
    if ref and erp.exists("Sales Order", ref):
        so = erp.get("Sales Order", ref)
        return (so if so.get("docstatus") == 1 else None), so.get("customer", ref), (so if so.get("docstatus") == 0 else None)
    customer = plant.resolve_customer(ref) or ref or "Sharma Motors"
    flt = [["customer", "like", f"%{customer}%"]]
    fields = ["name", "customer", "status", "docstatus", "delivery_date", "modified"]
    rows = erp.list("Sales Order", flt + [["docstatus", "=", 1]], fields, order_by="modified desc", limit=10)
    rows = [r for r in rows if r.get("status") not in ("Completed", "Closed", "Cancelled")]
    drafts = erp.list("Sales Order", flt + [["docstatus", "=", 0]], fields, order_by="modified desc", limit=1)
    so = erp.get("Sales Order", rows[0]["name"]) if rows else None
    return so, (so or {}).get("customer") or (rows or drafts or [{}])[0].get("customer") or customer, \
        (erp.get("Sales Order", drafts[0]["name"]) if drafts else None)


def order_delay(gw, speaker: str, ref: str, erp=None) -> dict:
    """Answer 'why will the <customer> order be late?' from live ERPNext reads. Tier 0: nothing is written."""
    plant, started = gw.plant, time.monotonic()
    erp = erp or erp_for(gw)
    if erp is None:
        return {"say": "I can't reach ERPNext right now, so I can't check that order. Nothing was looked up.", "found": False}
    F, reasons = _Facts(erp), []
    try:
        so, customer, draft = _find_order(erp, plant, ref)
        if not so:
            if draft:
                F.add("ERPNext", f"Only a draft order for {customer}, not yet approved", draft)
                say = f"{customer} has no booked order yet: {draft['name']} is still a draft waiting for approval."
            else:
                say = f"I found no open sales order for {customer} in ERPNext."
                F.add("ERPNext", f"No open Sales Order for {customer}")
            return _answer(gw, speaker, F, say, started, found=False)

        line = (so.get("items") or [{}])[0]
        code, qty = line.get("item_code", ""), float(line.get("qty") or 0)
        left = qty - float(line.get("delivered_qty") or 0)
        item = REVERSE_ITEMS.get(code, line.get("item_name") or code)
        product = plant.products.get(item, {})
        due = so.get("delivery_date") or line.get("delivery_date")
        F.add("ERPNext", f"Sales Order {so['name']}: {_num(qty)} {item}s for {so['customer']}, due {_day(due)}, {so.get('status', '')}", so)
        head = f"{so['name']} for {so['customer']}: {_num(left)} {item}s due {_day(due)}."

        # finished stock
        bins = erp.list("Bin", [["item_code", "=", code]], ["warehouse", "actual_qty"], limit=20)
        stock = sum(float(b.get("actual_qty") or 0) for b in bins)
        F.add("ERPNext", f"Stock of {item}: {_num(stock)} in all warehouses, {_num(max(0, left - stock))} still to make")
        if stock >= left:
            head += f" All {_num(left)} are in stock."

        # where it is made (the plant's own schedule)
        mid = product.get("made_on", "")
        machine = plant.get("machines", mid) if mid else None
        if machine:
            orders = [(no, o) for no, o in plant.table("orders").items() if o.get("part") == item and o.get("qty_left", 0) > 0]
            for no, o in orders:
                on = plant.get("machines", o["machine_id"]) or {}
                F.add("Production system", f"Production order {no}: {o['qty_left']} {item}s on {on.get('name', o['machine_id'])}, {on.get('status', '')}")

        # the part it needs: receipts that came short or damaged, orders still open
        for need in product.get("needs", []):
            ncode = N.ITEMS.get(need, {}).get("item_code")
            if not ncode:
                continue
            got = []
            for pr in _recent(erp, "Purchase Receipt"):
                for r in pr.get("items", []):
                    if r.get("item_code") == ncode:
                        got.append((pr, r))
            for pr, r in got[:1]:          # the newest receipt of that part says where its supply stands
                ok, bad = float(r.get("qty") or 0), float(r.get("rejected_qty") or 0)
                po = r.get("purchase_order") or ""
                ordered = _ordered(erp, po, ncode)
                short = (ordered - ok) if ordered else bad
                text = f"Purchase Receipt {pr['name']} from {pr.get('supplier', '')}: {_num(ok)} {need} accepted" + \
                       (f", {_num(bad)} rejected" if bad else "") + (f", against {_num(ordered)} ordered on {po}" if ordered else "")
                F.add("ERPNext", text, pr, what=text)
                if short > 0:
                    reasons.append(f"the {need} delivery came short ({_num(ok)} accepted" + (f" of {_num(ordered)}" if ordered else "") +
                                   (f", {_num(bad)} rejected" if bad else "") + ")")
            if not got:
                open_po = [(po, r) for po in _recent(erp, "Purchase Order") if po.get("status") not in ("Completed", "Closed")
                           for r in po.get("items", []) if r.get("item_code") == ncode and float(r.get("received_qty") or 0) < float(r.get("qty") or 0)]
                F.add("ERPNext", f"No Purchase Receipt for {need} yet")
                for po, r in open_po[:1]:
                    text = f"Purchase Order {po['name']} from {po.get('supplier', '')}: {_num(r.get('qty'))} {need} ordered, " \
                           f"{_num(r.get('received_qty'))} received, expected {_day(r.get('schedule_date') or po.get('schedule_date'))}"
                    F.add("ERPNext", text, po, what=text)

        # the machine that makes it: breakdowns and warranty claims
        if machine:
            ws = N.WORKSTATIONS.get(mid, machine["name"])
            downs = erp.list("Downtime Entry", [["workstation", "=", ws]],
                             ["name", "from_time", "to_time", "downtime", "stop_reason", "remarks", "docstatus"], order_by="from_time desc", limit=5)
            from .breakdown import is_open   # the breakdown module's own mark for a stop not yet closed
            still_down = lambda d: is_open(d) or not d.get("to_time") or d.get("to_time") == d.get("from_time")   # noqa: E731
            downs = [d for d in downs if still_down(d) or _minutes(d) >= 5]       # a stop of a minute or two is not a breakdown
            for dt in downs[:1]:
                mins = _minutes(dt)
                still = still_down(dt)
                when = str(dt.get("from_time") or "")[11:16]
                text = f"Downtime Entry {dt['name']}: {ws} " + (f"down since {when}, not back yet" if still else f"down {round(mins)} minutes from {when}") + \
                       (f" ({dt['stop_reason']})" if dt.get("stop_reason") else "")
                F.add("ERPNext", text, dt, doctype="Downtime Entry", what=text)
                reasons.append(f"{ws} " + ("is down and not back yet" if still else f"was down {_hours(mins)}"))
            if not downs:
                F.add("ERPNext", f"No downtime recorded on {ws}")
            serials = [p["serial"] for p in plant.installed_parts if p["machine_id"] == mid]
            claims = erp.list("Warranty Claim", [["serial_no", "in", serials]] if serials else [["description", "like", f"%{ws}%"]],
                              ["name", "status", "serial_no", "item_code", "complaint_date", "docstatus"], order_by="modified desc", limit=3)
            for wc in claims[:1]:
                part = REVERSE_ITEMS.get(wc.get("item_code"), wc.get("item_code") or "part")
                text = f"Warranty Claim {wc['name']} ({wc.get('status', '')}): {part} {wc.get('serial_no', '')} on {ws}"
                F.add("ERPNext", text, wc, doctype="Warranty Claim", what=text)
                if wc.get("status") != "Closed":
                    reasons.append(f"its failed {part} is under warranty claim {wc['name']}")
            if not claims:
                F.add("ERPNext", f"No warranty claim on {ws}")

        if reasons:
            say = f"{head} What holds it up: {_join(reasons, '; ')}. The ERPNext links are in the timeline."
        else:
            missing = [i["found"] for i in F.items if i["found"].startswith("No ")]
            say = f"{head} I found nothing in ERPNext holding it up" + (f": {_join([m[0].lower() + m[1:] for m in missing])}." if missing else ".")
        return _answer(gw, speaker, F, say, started, found=True, order=so["name"], reasons=reasons)
    except ErpError as err:
        F.add("ERPNext", f"ERPNext refused a read: {err.message}")
        return _answer(gw, speaker, F, f"ERPNext refused a read ({err.message[:80]}), so I can't answer that fully.", started, found=False)


def _ordered(erp, po: str, code: str) -> float:
    if not po:
        return 0.0
    try:
        doc = erp.get("Purchase Order", po)
    except ErpError:
        return 0.0
    return sum(float(r.get("qty") or 0) for r in doc.get("items", []) if r.get("item_code") == code)


def _minutes(dt: dict) -> float:
    if dt.get("downtime"):
        return float(dt["downtime"])
    try:
        a, b = datetime.fromisoformat(str(dt["from_time"])), datetime.fromisoformat(str(dt["to_time"]))
        return max(0.0, (b - a).total_seconds() / 60)
    except (KeyError, TypeError, ValueError):
        return 0.0


def _hours(mins: float) -> str:
    return f"{mins / 60:g} hours" if mins >= 90 and mins % 30 == 0 else f"{round(mins)} minutes"


def _join(xs: list[str], sep: str = ", ") -> str:
    """'a, b and c'; with sep '; ' (longer clauses): 'a; b; and c'."""
    return xs[0] if len(xs) == 1 else sep.join(xs[:-1]) + (";" if sep == "; " else "") + " and " + xs[-1]


def _answer(gw, speaker: str, F: _Facts, say: str, started: float, **extra) -> dict:
    """Report the reads on the event stream (a 'lookup' with no entry, and an 'erp' read), then the answer."""
    gw.emit("lookup", entry_id=None, speaker=speaker, items=F.items, question="order_delay")
    if F.refs:
        gw.emit("erp", entry_id=None, speaker=speaker, kind="get_context", status="read", ok=True, step="order_delay",
                docs=F.refs, ms=round((time.monotonic() - started) * 1000))
    return {"say": say, "facts": F.items, **extra}
