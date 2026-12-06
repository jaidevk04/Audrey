"""Demo step 5, ERPNext speaks first: a clerk lowers line-side stock in ERPNext, Audrey tells the floor and raises the refill.

FakeErp tests run always; ``test_real_erp_*`` needs ``ERP_TEST=1`` and the ERPNext in .env.
"""

import os
import time

import pytest

from audrey import stories
from audrey.erp import names as N
from audrey.erp.client import ErpClient
from audrey.erp.fake import FakeErp
from audrey.erp.link import ErpLink
from audrey.gateway import WATCHER, Gateway
from audrey.tools import Toolbox

CLERK = "lakshmi@plant.local"


def _setup(erp=None):
    gw = Gateway()
    erp = erp or FakeErp()
    lk = ErpLink(erp)
    lk.attach(gw)
    assert lk.connect()
    return gw, erp, lk


def _clerk_counts(erp: FakeErp, qty: float, by: str = CLERK) -> None:
    """What ERPNext holds after a clerk submits a Stock Reconciliation for the line-side bolts."""
    reco = erp.put("Stock Reconciliation", {"docstatus": 1}, by=by)
    erp.put("Stock Ledger Entry", {"item_code": "BOLT-M8", "warehouse": N.LINE_SIDE, "is_cancelled": 0, "voucher_type": "Stock Reconciliation",
                                   "voucher_no": reco["name"], "qty_after_transaction": qty, "creation": erp._now()}, by=by)
    erp.put("Bin", {"name": "BIN-M8-LINE", "item_code": "BOLT-M8", "warehouse": N.LINE_SIDE, "actual_qty": qty}, by=by)


def _ev(gw, type_, **where):
    return [e for e in gw.events if e["type"] == type_ and all(e.get(k) == v for k, v in where.items())]


def test_clerk_lowers_stock_audrey_alerts_once_and_raises_material_request():
    gw, erp, lk = _setup()
    lk.poll_once()                                 # first look sets the marks
    _clerk_counts(erp, 40)
    assert lk.poll_once() >= 1
    # the plant now holds ERPNext's number, and says where it came from
    assert gw.plant.get("line_stock", "ST-3")["items"]["m8 bolt"]["qty"] == 40
    change = _ev(gw, "erp", status="change")
    assert len(change) == 1 and change[0]["by_name"] == "Lakshmi" and change[0]["before"] == 60 and change[0]["qty"] == 40
    assert change[0]["docs"][0]["doctype"] == "Stock Reconciliation"
    assert any(r["action"].startswith("count from Stock Reconciliation") for r in gw.plant.receipts)
    # the refill went through the gateway as Audrey's own entry, and the plant rules let it through
    picks = [e for e in gw.entries.values() if e.kind == "request_line_pick"]
    assert len(picks) == 1 and picks[0].speaker == WATCHER and picks[0].status == "committed"
    told = {p for e in _ev(gw, "notify") for p in e["to"]}
    assert {"sunita", "raju"} <= told
    assert _ev(gw, "utterance", who="audrey", first=True)   # outside a story, Audrey's lines are emitted here
    mr = erp.all("Material Request")
    assert len(mr) == 1 and mr[0]["material_request_type"] == "Material Transfer" and mr[0]["docstatus"] == 1
    assert mr[0]["items"][0]["qty"] == 200 * 3 - 40 and mr[0]["set_from_warehouse"] == N.STORES
    # polled again, and a further drop while the refill is on its way: no second alert, no second request
    lk.poll_once()
    _clerk_counts(erp, 30)
    lk.poll_once()
    assert len([e for e in gw.entries.values() if e.kind == "request_line_pick"]) == 1
    assert len(erp.all("Material Request")) == 1
    assert gw.plant.get("line_stock", "ST-3")["items"]["m8 bolt"]["qty"] == 30


def test_audrey_own_stock_change_is_ignored():
    gw, erp, lk = _setup()
    lk.poll_once()
    _clerk_counts(erp, 40, by=erp.user)
    lk.poll_once()
    assert gw.plant.get("line_stock", "ST-3")["items"]["m8 bolt"]["qty"] == 60
    assert not _ev(gw, "erp", status="change") and not gw.entries


def test_rise_or_other_warehouse_mirrors_without_alert():
    gw, erp, lk = _setup()
    lk.poll_once()
    _clerk_counts(erp, 260)                          # above the minimum: count only
    erp.put("Bin", {"item_code": "BOLT-M8", "warehouse": N.STORES, "actual_qty": 10})   # stores, not line-side
    lk.poll_once()
    assert gw.plant.get("line_stock", "ST-3")["items"]["m8 bolt"]["qty"] == 260
    assert not gw.entries and not erp.all("Material Request")


def test_refill_delivered_writes_transfer_against_the_material_request():
    gw, erp, lk = _setup()
    lk.poll_once()
    _clerk_counts(erp, 40)
    lk.poll_once()
    mr = erp.all("Material Request")[0]
    r = Toolbox(gw).call("raju", "confirm_line_delivery", {"item": "M8 bolt", "station": "Station 3"})
    r = Toolbox(gw).call("raju", "confirm_entry", {"entry_id": r["entry_id"]})
    assert r["status"] == "committed"
    se = [d for d in erp.all("Stock Entry") if d.get("stock_entry_type") == "Material Transfer"]
    assert len(se) == 1
    row = se[0]["items"][0]
    assert row["material_request"] == mr["name"] and row["qty"] == 560
    assert row["s_warehouse"] == N.STORES and row["t_warehouse"] == N.LINE_SIDE
    assert gw.plant.get("line_stock", "ST-3")["items"]["m8 bolt"]["qty"] == 600
    ev = _ev(gw, "erp", kind="confirm_line_delivery")
    assert ev and ev[-1]["ok"] and {d["doctype"] for d in ev[-1]["docs"]} == {"Stock Entry", "Material Request"}


def test_second_server_reuses_the_material_request():
    erp = FakeErp()
    (gw1, _, lk1), (gw2, _, lk2) = _setup(erp), _setup(erp)
    lk1.poll_once(), lk2.poll_once()
    _clerk_counts(erp, 40)
    lk1.poll_once(), lk2.poll_once()
    assert len(erp.all("Material Request")) == 1     # both raised a pick in their own plant; ERPNext got one request
    assert all(gw.plant.get("line_stock", "ST-3")["items"]["m8 bolt"]["qty"] == 40 for gw in (gw1, gw2))


def test_recorded_story_with_fake_erp_writes_reco_request_and_transfer():
    gw, erp, lk = _setup()
    log = stories.play(gw, stories.find("line-erp-first"))
    assert all(r["ok"] for r in log), log
    assert erp.all("Stock Reconciliation") and erp.all("Material Request")
    assert [d for d in erp.all("Stock Entry") if d.get("stock_entry_type") == "Material Transfer"]


# ---------------------------------------------------------------- real ERPNext
def _clerk(real_erp) -> tuple[ErpClient, bool]:
    """A client for someone other than Audrey: ERP_CLERK_KEY/SECRET when set, else Audrey's own key (the change is then
    treated as foreign by giving the link a different user name, so only the 'who made it' check is not exercised)."""
    key, secret = os.environ.get("ERP_CLERK_KEY"), os.environ.get("ERP_CLERK_SECRET")
    if key and secret:
        return ErpClient(real_erp.url, key, secret), True
    return real_erp, False


def _line_qty(erp, warehouse: str = N.LINE_SIDE) -> float:
    return erp.value("Bin", [["item_code", "=", "BOLT-M8"], ["warehouse", "=", warehouse]], "actual_qty") or 0


def _reconcile(erp, qty: float, stores: float | None = None) -> dict:
    rows = [{"item_code": "BOLT-M8", "warehouse": N.LINE_SIDE, "qty": qty, "valuation_rate": 4}]
    if stores is not None:
        rows.append({"item_code": "BOLT-M8", "warehouse": N.STORES, "qty": stores, "valuation_rate": 4})
    return erp.create("Stock Reconciliation", {
        "company": N.COMPANY, "purpose": "Stock Reconciliation", "remarks": "Audrey test: office corrects line-side M8 bolts",
        "items": rows}, submit=True)


def test_real_erp_stock_reconciliation_makes_audrey_react(real_erp):
    clerk, separate = _clerk(real_erp)
    gw = Gateway()
    lk = ErpLink(real_erp)
    lk.attach(gw)
    assert lk.connect()
    if not separate:
        lk.user = "audrey-under-test"   # Audrey's own key made the change: count it as someone else's
    start, stores = _line_qty(real_erp), _line_qty(real_erp, N.STORES)
    lk.poll_once()
    reco = None
    try:
        reco = _reconcile(clerk, 40 if start != 40 else 35)
        new = _line_qty(real_erp)
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and gw.plant.get("line_stock", "ST-3")["items"]["m8 bolt"]["qty"] != new:
            lk.poll_once()
            time.sleep(0.5)
        assert gw.plant.get("line_stock", "ST-3")["items"]["m8 bolt"]["qty"] == new
        change = _ev(gw, "erp", status="change")[-1]
        assert change["docs"][0]["name"] == reco["name"]
        pick = next(e for e in gw.entries.values() if e.kind == "request_line_pick")
        assert pick.status == "committed" and pick.speaker == WATCHER
        mr_ev = _ev(gw, "erp", kind="request_line_pick")
        assert mr_ev and mr_ev[-1]["ok"], mr_ev
        mr = real_erp.get("Material Request", mr_ev[-1]["docs"][0]["name"])
        assert mr["docstatus"] == 1 and mr["material_request_type"] == "Material Transfer"
        # Raju brings it: the transfer is written against the request, which is then fulfilled
        tb = Toolbox(gw)
        r = tb.call("raju", "confirm_line_delivery", {"item": "M8 bolt", "station": "Station 3"})
        r = tb.call("raju", "confirm_entry", {"entry_id": r["entry_id"]})
        assert r["status"] == "committed"
        ev = _ev(gw, "erp", kind="confirm_line_delivery")[-1]
        assert ev["ok"], ev
        assert real_erp.get("Material Request", mr["name"])["status"] in ("Transferred", "Received", "Completed")
        assert _line_qty(real_erp) == new + mr["items"][0]["qty"]
    finally:
        if reco:   # put line-side and stores back as they were, for the other demo steps
            _reconcile(clerk, start, stores)
