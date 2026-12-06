"""Demo steps 1 and 6, the office: a sales order by voice reaches ERPNext only as the plant rules allow, and the
MD's question is answered from live ERPNext reads without writing anything.

FakeErp throughout, except the last test, which books a real Sales Order (ERP_TEST=1).
"""

from datetime import datetime, timedelta

from audrey.erp import names as N
from audrey.erp.fake import FakeErp
from audrey.erp.link import ErpLink
from audrey.gateway import Gateway
from audrey.plant import Plant
from audrey.tools import Toolbox

NOW = datetime(2026, 12, 6, 11, 0)     # a Sunday: "Friday" is 11 December
ORDER = {"customer": "Sharma Motors", "item": "housing cover", "qty": 200, "delivery": "Friday"}


def setup(erp=None):
    gw = Gateway(plant=Plant(now=NOW), clock=lambda: NOW)
    erp = erp if erp is not None else FakeErp()
    lk = ErpLink(erp)
    lk.attach(gw)
    assert lk.connect()
    return gw, Toolbox(gw), erp


def book(tb, discount):
    r = tb.call("neha", "book_sales_order", {**ORDER, "discount_pct": discount})
    return tb.call("neha", "confirm_entry", {"entry_id": r["entry_id"]}) if r["status"] == "read_back" else r


def erp_events(gw):
    return [e for e in gw.events if e["type"] == "erp"]


# ------------------------------------------------------------------ step 1

def test_five_percent_is_booked_at_once_as_a_submitted_sales_order():
    gw, tb, erp = setup()
    r = book(tb, 5)
    assert r["status"] == "committed" and "Sales order SO-1001 booked for Sharma Motors" in r["say"]
    [so] = erp.all("Sales Order")
    assert so["docstatus"] == 1 and so["customer"] == "Sharma Motors" and so["delivery_date"] == "2026-12-11"
    assert so["items"][0]["item_code"] == "HSG-COVER" and so["items"][0]["qty"] == 200 and so["items"][0]["rate"] == 340
    assert so["additional_discount_percentage"] == 5
    assert gw.plant.get("sales_orders", "SO-1001")["status"] == "booked"      # mirrored in the plant model
    assert all(ev["ok"] for ev in erp_events(gw))


def test_eight_percent_waits_as_a_draft_until_the_sales_manager_approves():
    gw, tb, erp = setup()
    r = book(tb, 8)
    assert r["status"] == "pending_approval" and r["needs_approval_from"] == "sales_manager"
    [draft] = erp.all("Sales Order")
    assert draft["docstatus"] == 0                        # in ERPNext, but not an order yet
    assert not gw.plant.table("sales_orders")             # and not in the plant either
    e = gw.decide("kavita", r["entry_id"], True)
    assert e.status == "committed" and "Kavita approved the 8 percent discount" in e.say
    [so] = erp.all("Sales Order")
    assert so["name"] == draft["name"] and so["docstatus"] == 1 and so["additional_discount_percentage"] == 8
    assert gw.plant.get("sales_orders", "SO-1001")["approved_by"] == "kavita"
    assert [ev["step"] for ev in erp_events(gw)] == ["order_waiting", "order_booked"]


def test_rejected_discount_leaves_nothing_in_erpnext():
    gw, tb, erp = setup()
    r = book(tb, 8)
    gw.decide("kavita", r["entry_id"], False, "max 5 for Sharma")
    assert erp.all("Sales Order") == [] and not gw.plant.table("sales_orders")


def test_unknown_customer_is_refused_and_nothing_written():
    gw, tb, erp = setup()
    r = tb.call("neha", "book_sales_order", {**ORDER, "customer": "Verma Traders"})
    assert r["status"] == "blocked" and "Verma Traders" in r["say"]
    assert erp.all("Sales Order") == [] and erp.calls == []


def test_unknown_item_and_too_big_a_discount_are_refused():
    _, tb, erp = setup()
    assert tb.call("neha", "book_sales_order", {**ORDER, "item": "widgets"})["status"] == "blocked"
    assert tb.call("neha", "book_sales_order", {**ORDER, "discount_pct": 20})["status"] == "blocked"
    assert erp.all("Sales Order") == []


# ------------------------------------------------------------------ step 6

def _seed_order(erp):
    return erp.put("Sales Order", {"customer": "Sharma Motors", "docstatus": 1, "status": "To Deliver and Bill",
                                   "delivery_date": "2026-12-11", "items": [{"item_code": "HSG-COVER", "qty": 200, "delivered_qty": 0}]})


def _ask(tb):
    return tb.call("rajiv", "get_context", {"topic": "order_delay", "id": "Sharma Motors"})


def test_md_answer_without_delay_facts_says_what_was_not_found():
    gw, tb, erp = setup()
    so = _seed_order(erp)
    r = _ask(tb)
    assert r["status"] == "ok" and r["saved"] is False and r["found"] is True
    assert so["name"] in r["say"] and "nothing in ERPNext holding it up" in r["say"]
    assert "no downtime recorded on Moulding Machine 4" in r["say"] and "no warranty claim" in r["say"]
    assert r["facts"][0]["url"].endswith(f"/desk/sales-order/{so['name']}")
    assert erp.calls == [] and not gw.entries                      # tier 0: nothing written anywhere
    look = [e for e in gw.events if e["type"] == "lookup" and e["entry_id"] is None]
    assert look and look[0]["speaker"] == "rajiv"


def test_md_answer_with_delay_facts_names_each_with_a_link():
    gw, tb, erp = setup()
    _seed_order(erp)
    po = erp.put("Purchase Order", {"docstatus": 1, "supplier": "SKF Distributors", "status": "To Receive and Bill",
                                    "items": [{"item_code": "BRG-6205", "qty": 50, "received_qty": 46}]})
    pr = erp.put("Purchase Receipt", {"docstatus": 1, "supplier": "SKF Distributors",
                                      "items": [{"item_code": "BRG-6205", "qty": 46, "rejected_qty": 2, "purchase_order": po["name"]}]})
    start = datetime(2026, 12, 6, 2, 10)
    dt = erp.put("Downtime Entry", {"docstatus": 0, "workstation": N.WORKSTATIONS["M4"], "from_time": start.isoformat(sep=" "),
                                    "to_time": (start + timedelta(minutes=120)).isoformat(sep=" "), "downtime": 120,
                                    "stop_reason": "Machine malfunction"})
    wc = erp.put("Warranty Claim", {"docstatus": 0, "status": "Open", "serial_no": "SM-8841", "item_code": "SERVO-MTR"})
    erp.calls.clear()
    r = _ask(tb)
    say = r["say"]
    assert "the bearing 6205 delivery came short (46 accepted of 50, 2 rejected)" in say
    assert "Moulding Machine 4 was down 2 hours" in say and wc["name"] in say
    linked = {f.get("name") for f in r["facts"] if f.get("url")}
    assert {pr["name"], dt["name"], wc["name"]} <= linked
    assert all(c[0] in ("method",) for c in erp.calls)             # reads only
    ev = [e for e in gw.events if e["type"] == "erp" and e["status"] == "read"][0]
    assert {d["name"] for d in ev["docs"]} >= {pr["name"], dt["name"], wc["name"]}


def test_md_answer_names_a_breakdown_that_is_still_open():
    """An open breakdown, as the breakdown module writes it: ERPNext needs an end, so it looks like a one-minute
    stop, and the " Open: " remark says it is still running. It must not be dropped as a short stop."""
    _, tb, erp = setup()
    _seed_order(erp)
    start = datetime(2026, 12, 6, 9, 2)
    erp.put("Downtime Entry", {"docstatus": 0, "workstation": N.WORKSTATIONS["M4"], "from_time": start.isoformat(sep=" "),
                               "to_time": (start + timedelta(minutes=1)).isoformat(sep=" "), "downtime": 1.0,
                               "stop_reason": "Machine malfunction",
                               "remarks": "Work order WO-1001: servo motor not rotating. Open: reported by Ravi through Audrey."})
    say = _ask(tb)["say"]
    assert "Moulding Machine 4 is down and not back yet" in say


def test_md_answer_when_there_is_no_order_or_no_erpnext():
    gw, tb, erp = setup()
    assert "no open sales order for Sharma Motors" in _ask(tb)["say"]
    tb2 = Toolbox(Gateway(plant=Plant(now=NOW), clock=lambda: NOW))
    assert "can't reach ERPNext" in tb2.call("rajiv", "get_context", {"topic": "order_delay", "id": "Sharma"})["say"]


# ------------------------------------------------------------------ against the real ERPNext

def test_real_erpnext_sales_order_after_approval(real_erp):
    gw, tb, erp = setup(real_erp)
    gw.clock = datetime.now                                   # real dates: ERPNext refuses a delivery date in the past
    r = book(tb, 8)
    assert r["status"] == "pending_approval", r
    docs = [d for ev in erp_events(gw) for d in ev["docs"]]
    assert all(ev["ok"] for ev in erp_events(gw)), erp_events(gw)
    name = docs[0]["name"]
    assert real_erp.get("Sales Order", name)["docstatus"] == 0
    gw.decide("kavita", r["entry_id"], True)
    assert all(ev["ok"] for ev in erp_events(gw)), erp_events(gw)
    so = real_erp.get("Sales Order", name)
    try:
        assert so["docstatus"] == 1 and so["customer"] == "Sharma Motors"
        assert so["additional_discount_percentage"] == 8 and so["items"][0]["item_code"] == "HSG-COVER"
        assert round(so["grand_total"]) == round(200 * 340 * 0.92)
        answer = Toolbox(gw).call("rajiv", "get_context", {"topic": "order_delay", "id": name})
        assert answer["found"] and name in answer["say"], answer
    finally:
        real_erp.cancel("Sales Order", name)                  # leave the demo's own Sharma order as the newest open one
