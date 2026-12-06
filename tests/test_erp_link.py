"""The ERP link: commits become ERP documents, undo reverses them, people's changes in ERPNext reach Audrey.

Runs against FakeErp, so no ERPNext is needed. Each demo-step module has its own tests.
"""

from audrey.erp import link
from audrey.erp.fake import FakeErp
from audrey.erp.link import ErpLink
from audrey.gateway import Gateway


def _with_handlers(monkeypatch):
    entry, change = {}, []
    monkeypatch.setattr(link, "ENTRY_HANDLERS", entry)
    monkeypatch.setattr(link, "CHANGE_HANDLERS", change)
    monkeypatch.setattr(link, "_loaded", True)
    return entry, change


def _connected(gw):
    erp = FakeErp()
    lk = ErpLink(erp)
    lk.attach(gw)
    assert lk.connect()
    return erp, lk


def test_committed_entry_writes_erp_document_and_event(monkeypatch):
    _with_handlers(monkeypatch)

    @link.on_entry("record_goods_receipt", "committed")
    def receipt(ctx):
        doc = ctx.erp.create("Purchase Receipt", {"supplier": "SKF Distributors"}, submit=True)
        return [ctx.ref(doc, "Delivery recorded")]

    gw = Gateway()
    erp, lk = _connected(gw)
    e = gw.propose("imran", "record_goods_receipt", {"invoice_no": "7719", "item": "bearing 6205", "received_qty": 50, "damaged_qty": 0})
    gw.confirm("imran", e.id)
    assert len(erp.all("Purchase Receipt")) == 1
    ev = [x for x in gw.events if x["type"] == "erp"]
    assert ev and ev[0]["ok"] and ev[0]["docs"][0]["doctype"] == "Purchase Receipt"
    assert lk.docs[e.id][0]["docstatus"] == 1


def test_failure_is_reported_not_raised(monkeypatch):
    _with_handlers(monkeypatch)

    @link.on_entry("record_goods_receipt", "committed")
    def receipt(ctx):
        raise link.ErpError(417, "Supplier is mandatory")

    gw = Gateway()
    _connected(gw)
    e = gw.propose("imran", "record_goods_receipt", {"invoice_no": "7719", "item": "bearing 6205", "received_qty": 50, "damaged_qty": 0})
    out = gw.confirm("imran", e.id)
    assert out.status == "committed"   # the plant record stands; the page shows the ERP refusal
    ev = [x for x in gw.events if x["type"] == "erp"][0]
    assert not ev["ok"] and "Supplier is mandatory" in ev["error"]


def test_undo_cancels_what_was_written(monkeypatch):
    _with_handlers(monkeypatch)

    @link.on_entry("record_goods_receipt", "committed")
    def receipt(ctx):
        return [ctx.ref(ctx.erp.create("Purchase Receipt", {}, submit=True), "Delivery")]

    gw = Gateway()
    erp, _ = _connected(gw)
    e = gw.propose("imran", "record_goods_receipt", {"invoice_no": "7719", "item": "bearing 6205", "received_qty": 50, "damaged_qty": 0})
    gw.confirm("imran", e.id)
    gw.undo("imran")
    assert erp.all("Purchase Receipt")[0]["docstatus"] == 2


def test_change_by_a_person_reaches_handler_but_audrey_own_does_not(monkeypatch):
    _, _ = _with_handlers(monkeypatch)
    seen = []

    @link.on_change("Bin", fields=["item_code", "actual_qty"])
    def moved(ctx, doc):
        seen.append(doc["item_code"])

    gw = Gateway()
    erp, lk = _connected(gw)
    lk.poll_once()                                   # first look sets the mark
    erp.put("Bin", {"item_code": "BOLT-M8", "actual_qty": 40})            # a clerk
    erp.put("Bin", {"item_code": "GASKET", "actual_qty": 10}, by=erp.user)  # Audrey herself
    lk.poll_once()
    assert seen == ["BOLT-M8"]


def test_link_does_nothing_when_not_connected(monkeypatch):
    _with_handlers(monkeypatch)
    called = []
    link.on_entry("record_goods_receipt", "committed")(lambda ctx: called.append(1))
    gw = Gateway()
    lk = ErpLink(FakeErp())
    lk.attach(gw)                                    # never connected
    e = gw.propose("imran", "record_goods_receipt", {"invoice_no": "7719", "item": "bearing 6205", "received_qty": 50, "damaged_qty": 0})
    gw.confirm("imran", e.id)
    assert not called
