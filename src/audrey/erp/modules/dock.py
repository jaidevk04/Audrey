"""Demo step 2, the dock: a delivery Imran calls out becomes a Purchase Receipt in ERPNext.

A full delivery: once the gateway commits ``record_goods_receipt``, a submitted Purchase Receipt
against the invoice's Purchase Order (accepted qty into Stores, damaged qty as rejected into
Rejected), so stock moves and the PO's received % moves with it.

A short or damaged delivery waits for the stores supervisor. While the gateway entry is
``pending_approval`` a *draft* Purchase Receipt sits in ERPNext in the workflow state
"Waiting for Stores". Lakshmi can approve it in either place:

- in ERPNext's desk (Approve / Reject on the receipt): ``stores_decided`` sees her change and calls
  ``gw.decide("lakshmi", ...)``, so the plant rules run once more and the worker is told as usual;
- in Audrey's Approvals tab: the gateway decides directly, and the draft follows.

Either way ERPNext only submits the receipt after the gateway entry is committed: the "Receive"
step of the workflow belongs to a role only Audrey's API user has, so nobody can book the stock in
ERPNext past the plant rules. A rejection (or a cancelled or expired request) deletes the draft.
"""

from __future__ import annotations

from datetime import date

from .. import names as N
from ..link import Ctx, on_change, on_entry, seed_step

PR = "Purchase Receipt"
PO = "Purchase Order"
WORKFLOW = "Audrey dock approval"
GATEWAY_ROLE = "Audrey Gateway"          # only Audrey's API user: the step that books stock
APPROVER_ROLE = "Stock Manager"          # the stores supervisor's role in ERPNext
APPROVER = "lakshmi"
WAITING, APPROVED, REJECTED, RECEIVED = "Waiting for Stores", "Approved", "Rejected", "Received"


# ------------------------------------------------------------------ words
def _plural(unit: str, n: int) -> str:
    if n == 1 or not unit:
        return unit
    return unit + ("es" if unit.endswith(("x", "s", "ch", "sh")) else "s")


def _facts(ctx: Ctx) -> dict:
    """What the gateway decided, in plant words: invoice, item, counts."""
    f = ctx.entry.fields
    inv_no = "".join(c for c in str(f["invoice_no"]) if c.isdigit()) or str(f["invoice_no"])
    inv = ctx.plant.invoices[inv_no]
    received, damaged = int(f["received_qty"]), int(f.get("damaged_qty") or 0)
    return {"invoice_no": inv_no, "item": inv["item"], "unit": inv["unit"], "invoiced": inv["qty"], "supplier": inv["supplier"],
            "received": received, "damaged": damaged, "accepted": max(0, received - damaged),
            "short": max(0, inv["qty"] - received)}


def _what(x: dict, po: str) -> str:
    s = f"Delivery of {x['received']} {_plural(x['unit'], x['received'])} of {x['item']} against {po}"
    extra = [f"{x['damaged']} rejected"] if x["damaged"] else []
    extra += [f"{x['short']} short"] if x["short"] else []
    return s + (", " + ", ".join(extra) if extra else ", all accepted into Stores")


# ------------------------------------------------------------------ ERPNext lookups
def open_po(erp, invoice_no: str) -> dict:
    """The invoice's Purchase Order that has nothing received against it yet.

    Each demo run is a fresh truck, so a run never receives against a PO an earlier run already
    used (that would be over-receipt). When every PO for the invoice has been used, a new one is
    raised for the same invoice, exactly as the seed raised the first."""
    from ..seed import invoice_ref
    for row in erp.list(PO, [["order_confirmation_no", "=", invoice_ref(invoice_no)], ["docstatus", "=", 1]],
                        ["name", "per_received"], order_by="creation asc", limit=50):
        if (row.get("per_received") or 0) > 0:
            continue
        if erp.first(PR, [[f"{PR} Item", "purchase_order", "=", row["name"]], ["docstatus", "<", 2]]):
            continue          # a receipt (perhaps a draft waiting for stores) already uses it
        return erp.get(PO, row["name"])
    return new_po(erp, invoice_no)


def new_po(erp, invoice_no: str) -> dict:
    from ..seed import PLANT, invoice_ref
    inv = PLANT["invoices"][invoice_no]
    it = N.ITEMS[inv["item"]]
    today = date.today().isoformat()
    return erp.create(PO, {
        "supplier": inv["supplier"], "company": N.COMPANY, "transaction_date": today, "schedule_date": today,
        "order_confirmation_no": invoice_ref(invoice_no),
        "items": [{"item_code": it["item_code"], "qty": inv["qty"], "rate": it["rate"], "uom": it["uom"],
                   "warehouse": N.STORES, "schedule_date": today}],
    }, submit=True)


def _receipt(ctx: Ctx, x: dict, po: dict, remark: str) -> dict:
    """Purchase Receipt fields, linked row by row to the PO so its received % moves."""
    code = N.item_code(x["item"])
    row = next((r for r in po.get("items", []) if r.get("item_code") == code), None) or {}
    return {
        "supplier": po.get("supplier") or x["supplier"], "company": N.COMPANY, "posting_date": date.today().isoformat(),
        "currency": po.get("currency"), "set_warehouse": N.STORES, "rejected_warehouse": N.REJECTED,
        "supplier_delivery_note": f"INV-{x['invoice_no']}", "remarks": remark,
        "items": [{
            "item_code": code, "qty": x["accepted"], "received_qty": x["received"], "rejected_qty": x["damaged"],
            "rate": row.get("rate", N.ITEMS[x["item"]]["rate"]), "uom": row.get("uom", N.ITEMS[x["item"]]["uom"]),
            "conversion_factor": row.get("conversion_factor", 1), "warehouse": N.STORES, "rejected_warehouse": N.REJECTED,
            "purchase_order": po["name"], "purchase_order_item": row.get("name"),
        }],
    }


def _remark(ctx: Ctx, x: dict) -> str:
    who = ctx.plant.people.get(ctx.entry.speaker, {}).get("name", ctx.entry.speaker)
    dmg = f", {x['damaged']} damaged" if x["damaged"] else ""
    short = f", {x['short']} short of the invoiced {x['invoiced']}" if x["short"] else ""
    return f"Audrey entry {ctx.entry.id}: {who} counted {x['received']} {_plural(x['unit'], x['received'])} of {x['item']} at Dock 1{dmg}{short}."


def _draft(ctx: Ctx) -> dict | None:
    """The draft receipt written while this entry waited for stores, if there is one."""
    names = [d["name"] for d in ctx.docs if d["doctype"] == PR]
    return {"doctype": PR, "name": names[-1]} if names else None


def _entry_for(link, receipt: str) -> str | None:
    return next((eid for eid, docs in link.docs.items() if any(d["doctype"] == PR and d["name"] == receipt for d in docs)), None)


def _comment(erp, name: str, text: str) -> None:
    erp.create("Comment", {"comment_type": "Comment", "reference_doctype": PR, "reference_name": name, "content": text})


def _po_words(erp, po: str) -> str:
    try:
        pct = erp.get(PO, po).get("per_received")
    except Exception:  # noqa: BLE001 - the receipt is what matters; the PO figure is a courtesy
        return ""
    return f"; {po} now {round(pct or 0)}% received" if pct is not None else ""


# ------------------------------------------------------------------ gateway -> ERPNext
@on_entry("record_goods_receipt", "pending_approval")
def draft_for_stores(ctx: Ctx) -> list[dict]:
    """Short or damaged: a draft receipt waiting in ERPNext for the stores supervisor."""
    if ctx.entry.status != "pending_approval":   # already decided in Audrey before this ran: the commit writes it
        return []
    x = _facts(ctx)
    po = open_po(ctx.erp, x["invoice_no"])
    name = ctx.plant.people.get(APPROVER, {}).get("name", APPROVER)
    doc = ctx.erp.create(PR, _receipt(ctx, x, po, _remark(ctx, x) + f" Waiting for {name} (stores) to approve."))
    doc = ctx.erp.apply_workflow(PR, doc["name"], "Send to Stores") or doc
    what = _what(x, po["name"]).replace("Delivery of", "Draft receipt for", 1) + f", waiting for {name} to approve in ERPNext"
    return [{**ctx.ref(doc, what), "awaiting": APPROVER}]


@on_entry("record_goods_receipt", "committed")
def receipt(ctx: Ctx) -> list[dict]:
    """The gateway saved the delivery: submit the receipt (the approved draft, or a new one)."""
    x = _facts(ctx)
    draft = _draft(ctx)
    if not draft:
        po = open_po(ctx.erp, x["invoice_no"])
        doc = ctx.erp.create(PR, _receipt(ctx, x, po, _remark(ctx, x)), submit=True)
        return [ctx.ref(doc, _what(x, po["name"]) + _po_words(ctx.erp, po["name"]))]
    doc = ctx.erp.get(PR, draft["name"])
    po = doc["items"][0]["purchase_order"] if doc.get("items") else ""
    if doc.get("workflow_state") == WAITING:          # approved in Audrey's own Approvals tab: ERPNext follows
        approver = ctx.plant.people.get(ctx.entry.approver or "", {}).get("name", ctx.entry.approver)
        ctx.erp.apply_workflow(PR, doc["name"], "Approve")
        _comment(ctx.erp, doc["name"], f"Approved by {approver} in Audrey (entry {ctx.entry.id}).")
    doc = ctx.erp.apply_workflow(PR, doc["name"], "Receive") or ctx.erp.get(PR, doc["name"])
    if doc.get("docstatus") != 1:                       # a workflow without a submitting step: submit it
        doc = ctx.erp.submit(PR, doc["name"])
    return [ctx.ref(doc, _what(x, po) + _po_words(ctx.erp, po))]


def drop_draft(ctx: Ctx) -> list[dict]:
    """Rejected, cancelled or expired: nothing was saved in the plant, so the draft goes too."""
    draft = _draft(ctx)
    if not draft or not ctx.erp.exists(PR, draft["name"]):
        return []
    ctx.erp.delete(PR, draft["name"])
    why = {"rejected": f"{ctx.plant.people.get(ctx.entry.approver or '', {}).get('name', 'Stores')} rejected it",
           "cancelled": "the request was cancelled", "expired": "nobody approved in time"}[ctx.status]
    return [{**draft, "url": ctx.erp.link(PR, draft["name"]), "docstatus": 2, "what": f"Draft receipt {draft['name']} deleted: {why}"}]


for _status in ("rejected", "cancelled", "expired"):
    on_entry("record_goods_receipt", _status)(drop_draft)


# ------------------------------------------------------------------ ERPNext -> gateway
@on_change(PR, fields=["workflow_state", "docstatus"])
def stores_decided(ctx: Ctx, doc: dict) -> None:
    """Lakshmi pressed Approve or Reject on a waiting receipt in ERPNext: the gateway decides, as if on her phone."""
    if doc.get("workflow_state") not in (APPROVED, REJECTED):
        return
    eid = _entry_for(ctx.link, doc["name"])
    person = N.person(doc.get("modified_by"))
    if not eid or not person:
        return

    def decide(gw):
        e = gw.entries.get(eid)
        if not e or e.status != "pending_approval":
            return None
        return gw.decide(person, eid, doc["workflow_state"] == APPROVED)

    ctx.gateway(decide)


# ------------------------------------------------------------------ seed
LAKSHMI_PASSWORD = "Stores-Lakshmi-2026"   # local throwaway test instance only


@seed_step(order=30)
def seed_dock(erp) -> None:
    """The stores supervisor's ERPNext login, and the approval workflow on Purchase Receipt."""
    from ..seed import ensure

    ensure(erp, "Role", GATEWAY_ROLE, {"role_name": GATEWAY_ROLE, "desk_access": 1})
    me = erp.get("User", N.API_USER)
    if GATEWAY_ROLE not in {r["role"] for r in me.get("roles", [])}:
        erp.update("User", N.API_USER, {"roles": [*me["roles"], {"role": GATEWAY_ROLE}]})

    who = N.user(APPROVER)
    if not erp.exists("User", who):
        erp.create("User", {"email": who, "first_name": "Lakshmi", "user_type": "System User", "send_welcome_email": 0,
                            "new_password": LAKSHMI_PASSWORD, "roles": [{"role": APPROVER_ROLE}, {"role": "Stock User"}]})

    for state, style in (("Draft", ""), (WAITING, "Warning"), (APPROVED, "Success"), (REJECTED, "Danger"),
                         (RECEIVED, "Primary"), ("Cancelled", "Inverse")):
        ensure(erp, "Workflow State", state, {"workflow_state_name": state, "style": style})
    for action in ("Send to Stores", "Approve", "Reject", "Receive"):
        ensure(erp, "Workflow Action Master", action, {"workflow_action_name": action})

    wf = {
        "workflow_name": WORKFLOW, "document_type": PR, "is_active": 1, "workflow_state_field": "workflow_state",
        "send_email_alert": 0, "override_status": 0,
        "states": [
            {"state": "Draft", "doc_status": "0", "allow_edit": "Stock User"},
            {"state": WAITING, "doc_status": "0", "allow_edit": APPROVER_ROLE},
            {"state": APPROVED, "doc_status": "0", "allow_edit": APPROVER_ROLE},
            {"state": REJECTED, "doc_status": "0", "allow_edit": APPROVER_ROLE},
            {"state": RECEIVED, "doc_status": "1", "allow_edit": GATEWAY_ROLE},
            {"state": "Cancelled", "doc_status": "2", "allow_edit": APPROVER_ROLE},
        ],
        "transitions": [
            {"state": "Draft", "action": "Send to Stores", "next_state": WAITING, "allowed": GATEWAY_ROLE, "allow_self_approval": 1},
            {"state": WAITING, "action": "Approve", "next_state": APPROVED, "allowed": APPROVER_ROLE, "allow_self_approval": 1},
            {"state": WAITING, "action": "Reject", "next_state": REJECTED, "allowed": APPROVER_ROLE, "allow_self_approval": 1},
            {"state": APPROVED, "action": "Receive", "next_state": RECEIVED, "allowed": GATEWAY_ROLE, "allow_self_approval": 1},
        ],
    }
    if erp.exists("Workflow", WORKFLOW):
        erp.update("Workflow", WORKFLOW, {k: wf[k] for k in ("is_active", "send_email_alert", "states", "transitions")})
    else:
        erp.create("Workflow", wf)
