"""Demo step 2, the dock: deliveries become Purchase Receipts; a short one waits for Lakshmi in ERPNext.

FakeErp tests run always. The ``real_erp`` tests (ERP_TEST=1) play the dock story against the ERPNext in .env.
"""

import httpx
import pytest

from audrey import stories
from audrey.erp import names as N
from audrey.erp.link import ErpLink
from audrey.erp.modules import dock
from audrey.gateway import Gateway

FULL = {"invoice_no": "7733", "received_qty": 10}
SHORT = {"invoice_no": "7719", "received_qty": 48, "damaged_qty": 2}
STEPS = {("Draft", "Send to Stores"): dock.WAITING, (dock.WAITING, "Approve"): dock.APPROVED,
         (dock.WAITING, "Reject"): dock.REJECTED, (dock.APPROVED, "Receive"): dock.RECEIVED}


def _fake(fake_erp):
    """FakeErp with the two invoice POs and the dock workflow's states (Receive submits, as in ERPNext)."""
    for inv, item, qty in (("7719", "BRG-6205", 50), ("7733", "SEAL-MAIN", 10)):
        fake_erp.put("Purchase Order", {"name": f"PO-{inv}", "order_confirmation_no": f"INV-{inv}", "docstatus": 1, "per_received": 0,
                                        "supplier": "SKF Distributors", "currency": "INR",
                                        "items": [{"name": f"POI-{inv}", "item_code": item, "qty": qty, "rate": 10, "uom": "Box"}]})

    def apply_workflow(doctype, name, action):
        doc = fake_erp.get(doctype, name)
        state = STEPS[(doc.get("workflow_state") or "Draft", action)]
        fake_erp.calls.append(("workflow", doctype, name, action))
        return fake_erp.put(doctype, {"name": name, "workflow_state": state, **({"docstatus": 1} if state == dock.RECEIVED else {})},
                            by=fake_erp.user)

    fake_erp.apply_workflow = apply_workflow
    gw = Gateway()
    lk = ErpLink(fake_erp)
    lk.attach(gw)
    assert lk.connect()
    return gw, lk


def _deliver(gw, fields):
    e = gw.propose("imran", "record_goods_receipt", fields)
    return gw.confirm("imran", e.id)


def _erp_events(gw, status=None):
    return [ev for ev in gw.events if ev["type"] == "erp" and (status is None or ev["status"] == status)]


def _actions(erp):
    return [c[3] for c in erp.calls if c[0] == "workflow"]


def test_full_delivery_is_a_submitted_receipt_against_the_po(fake_erp):
    gw, _ = _fake(fake_erp)
    e = _deliver(gw, FULL)
    assert e.status == "committed"
    [pr] = fake_erp.all("Purchase Receipt")
    assert pr["docstatus"] == 1
    row = pr["items"][0]
    assert (row["qty"], row["received_qty"], row["rejected_qty"]) == (10, 10, 0)
    assert (row["purchase_order"], row["purchase_order_item"], row["warehouse"]) == ("PO-7733", "POI-7733", N.STORES)
    [ev] = _erp_events(gw, "committed")
    assert ev["ok"] and ev["docs"][0]["what"].startswith("Delivery of 10 pieces of main seal against PO-7733, all accepted")
    assert _actions(fake_erp) == []           # no approval, no workflow


def test_short_delivery_waits_as_a_draft_then_the_same_draft_is_submitted(fake_erp):
    gw, lk = _fake(fake_erp)
    e = _deliver(gw, SHORT)
    assert e.status == "pending_approval"
    [pr] = fake_erp.all("Purchase Receipt")
    assert pr["docstatus"] == 0 and pr["workflow_state"] == dock.WAITING
    row = pr["items"][0]
    assert (row["qty"], row["received_qty"], row["rejected_qty"], row["rejected_warehouse"]) == (46, 48, 2, N.REJECTED)
    assert _erp_events(gw, "pending_approval")[0]["docs"][0]["awaiting"] == "lakshmi"

    gw.decide("lakshmi", e.id, True)          # from Audrey's own Approvals tab
    assert e.status == "committed"
    [pr] = fake_erp.all("Purchase Receipt")   # still one receipt: the draft, now submitted
    assert pr["docstatus"] == 1 and pr["workflow_state"] == dock.RECEIVED
    assert _actions(fake_erp) == ["Send to Stores", "Approve", "Receive"]
    assert any(c[1] == "Comment" and "Approved by Lakshmi in Audrey" in c[2]["content"] for c in fake_erp.calls if c[0] == "create")
    what = _erp_events(gw, "committed")[0]["docs"][0]["what"]
    assert what.startswith("Delivery of 48 boxes of bearing 6205 against PO-7719, 2 rejected, 2 short")


def test_lakshmi_approves_in_erpnext_and_the_gateway_commits(fake_erp):
    gw, lk = _fake(fake_erp)
    e = _deliver(gw, SHORT)
    lk.poll_once()                            # first look sets the mark
    [pr] = fake_erp.all("Purchase Receipt")
    fake_erp.put("Purchase Receipt", {"name": pr["name"], "workflow_state": dock.APPROVED}, by=N.user("lakshmi"))
    assert lk.poll_once() >= 1
    assert e.status == "committed" and e.approver == "lakshmi"
    assert any(ev["type"] == "notify" and ev["to"] == ["imran"] for ev in gw.events)   # the worker hears it
    [pr] = fake_erp.all("Purchase Receipt")
    assert pr["docstatus"] == 1
    assert _actions(fake_erp) == ["Send to Stores", "Receive"]   # she approved; Audrey only books it


def test_rejected_in_erpnext_deletes_the_draft(fake_erp):
    gw, lk = _fake(fake_erp)
    e = _deliver(gw, SHORT)
    lk.poll_once()
    [pr] = fake_erp.all("Purchase Receipt")
    fake_erp.put("Purchase Receipt", {"name": pr["name"], "workflow_state": dock.REJECTED}, by=N.user("lakshmi"))
    lk.poll_once()
    assert e.status == "rejected"
    assert fake_erp.all("Purchase Receipt") == []
    assert "deleted: Lakshmi rejected it" in _erp_events(gw, "rejected")[0]["docs"][0]["what"]


def test_rejected_in_audrey_deletes_the_draft(fake_erp):
    gw, _ = _fake(fake_erp)
    e = _deliver(gw, SHORT)
    gw.decide("lakshmi", e.id, False)
    assert fake_erp.all("Purchase Receipt") == []


def test_someone_else_approving_in_erpnext_is_not_lakshmi(fake_erp):
    gw, lk = _fake(fake_erp)
    e = _deliver(gw, SHORT)
    lk.poll_once()
    [pr] = fake_erp.all("Purchase Receipt")
    fake_erp.put("Purchase Receipt", {"name": pr["name"], "workflow_state": dock.APPROVED}, by="Administrator")
    lk.poll_once()
    assert e.status == "pending_approval"


def test_dock_stories_still_play(fake_erp):
    for sid in ("dock-deliveries", "dock-shortage", "dock-duplicate", "dock-misheard"):
        gw, _ = _fake(fake_erp.__class__())
        log = stories.play(gw, stories.find(sid))
        assert all(r["ok"] for r in log), (sid, log)


# ------------------------------------------------------------------ real ERPNext
def _po_of(erp, pr):
    return erp.get("Purchase Order", pr["items"][0]["purchase_order"])


def _receipt_for(erp, lk, entry_id):
    return erp.get("Purchase Receipt", lk.docs[entry_id][-1]["name"])


def test_real_dock_story_writes_purchase_receipts(real_erp):
    dock.seed_dock(real_erp)
    gw = Gateway()
    lk = ErpLink(real_erp)
    lk.attach(gw)
    assert lk.connect()
    log = stories.play(gw, stories.find("dock-deliveries"))
    assert all(r["ok"] for r in log), log
    errors = [ev["error"] for ev in _erp_events(gw) if not ev["ok"]]
    assert not errors, errors
    full, short = [e for e in gw.entries.values() if e.kind == "record_goods_receipt"]
    pr = _receipt_for(real_erp, lk, full.id)
    assert pr["docstatus"] == 1 and pr["items"][0]["qty"] == 10
    assert _po_of(real_erp, pr)["per_received"] == 100
    pr = _receipt_for(real_erp, lk, short.id)
    assert pr["docstatus"] == 1 and pr["workflow_state"] == dock.RECEIVED
    assert (pr["items"][0]["qty"], pr["items"][0]["rejected_qty"]) == (46, 2)
    assert len({d["name"] for d in lk.docs[short.id]}) == 1          # the approved draft, not a second receipt
    po = _po_of(real_erp, pr)
    assert 0 < po["per_received"] < 100 and po["status"] == "To Receive and Bill"


def _as_lakshmi(erp):
    http = httpx.Client(base_url=erp.url, timeout=30)
    http.post("/api/method/login", data={"usr": N.user("lakshmi"), "pwd": dock.LAKSHMI_PASSWORD}).raise_for_status()
    return http


def _apply(http, name, action):
    doc = http.get(f"/api/resource/Purchase Receipt/{name}").json()["data"]
    return http.post("/api/method/frappe.model.workflow.apply_workflow", json={"doc": doc, "action": action})


@pytest.mark.parametrize("action", ["Approve", "Reject"])
def test_real_lakshmi_decides_in_erpnext(real_erp, action):
    dock.seed_dock(real_erp)
    gw = Gateway()
    lk = ErpLink(real_erp)
    lk.attach(gw)
    assert lk.connect()
    e = _deliver(gw, SHORT)
    assert e.status == "pending_approval"
    lk.poll_once()
    name = lk.docs[e.id][0]["name"]
    http = _as_lakshmi(real_erp)
    assert _apply(http, name, "Receive").status_code >= 400         # she cannot book stock past the gateway
    assert _apply(http, name, action).status_code == 200
    lk.poll_once()
    if action == "Approve":
        assert e.status == "committed" and e.approver == "lakshmi"
        pr = real_erp.get("Purchase Receipt", name)
        assert pr["docstatus"] == 1 and pr["workflow_state"] == dock.RECEIVED
    else:
        assert e.status == "rejected"
        assert not real_erp.exists("Purchase Receipt", name)
