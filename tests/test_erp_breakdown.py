"""Demo step 4, the breakdown: what a committed warranty claim, spare and breakdown write to ERPNext.

FakeErp tests run always; ``test_story_writes_real_documents`` plays the story against the ERPNext in .env (ERP_TEST=1).
"""

from datetime import date, datetime, timedelta

from audrey import stories
from audrey.erp import names as N
from audrey.erp.link import ErpLink
from audrey.erp.modules import breakdown
from audrey.gateway import Gateway
from audrey.plant import Plant
from audrey.tools import Toolbox

NOW = datetime(2026, 12, 6, 9, 0)


def _gw(erp):
    gw = Gateway(plant=Plant(now=NOW), clock=lambda: NOW)
    lk = ErpLink(erp)
    lk.attach(gw)
    assert lk.connect()
    return gw, lk


def _seeded(fake_erp):
    breakdown.seed(fake_erp)
    for serial, days in (("SM-8841", 185), ("SM-7702", -2)):   # as the base seed has them: in warranty / two days out
        fake_erp.put("Serial No", {"name": serial, "item_code": "SERVO-MTR", "warranty_expiry_date": (NOW.date() + timedelta(days=days)).isoformat()})
    return fake_erp


def _erp_events(gw):
    return [e for e in gw.events if e["type"] == "erp"]


def _say(gw, who, tool, args):
    """A worker asks; a read-back is answered yes."""
    tb = Toolbox(gw)
    r = tb.call(who, tool, args)
    return tb.call(who, "confirm_entry", {"entry_id": r["entry_id"]}) if r["status"] == "read_back" else r


def _claim(gw, who, machine):
    return _say(gw, who, "file_warranty_claim", {"machine": machine, "part": "servo motor", "fault": "no rotation"})


def test_in_warranty_claim_files_claim_books_visit_and_holds_spare(fake_erp):
    erp = _seeded(fake_erp)
    gw, _ = _gw(erp)
    r = _claim(gw, "ravi", "Machine 4")
    assert r["status"] == "committed"
    [wc] = erp.all("Warranty Claim")
    assert wc["serial_no"] == "SM-8841" and wc["status"] == "Open" and wc["customer"] == breakdown.PLANT_CUSTOMER
    assert wc["warranty_amc_status"] == "Under Warranty" and "no rotation" in wc["complaint"] and wc["from_company"] == "Servotek"
    [mv] = erp.all("Maintenance Visit")
    assert mv["maintenance_type"] == "Breakdown" and mv["docstatus"] == 0            # booked, not yet done
    assert (mv["mntc_date"], mv["mntc_time"]) == ("2026-12-07", "10:00:00")          # the time the workflow chose
    p = mv["purposes"][0]
    assert p["serial_no"] == "SM-8841" and p["service_person"] == "Servotek service engineer"
    assert (p["prevdoc_doctype"], p["prevdoc_docname"]) == ("Warranty Claim", wc["name"])
    [mr] = erp.all("Material Request")
    assert mr["material_request_type"] == "Material Issue" and mr["set_warehouse"] == N.STORES and mr["docstatus"] == 1
    assert mr["items"][0]["item_code"] == "SERVO-MTR" and mr["items"][0]["qty"] == 1
    assert all(e["ok"] for e in _erp_events(gw))


def test_two_days_out_files_nothing_until_approved_then_only_a_paid_visit(fake_erp):
    erp = _seeded(fake_erp)
    gw, _ = _gw(erp)
    r = _claim(gw, "ravi", "Machine 6")
    assert r["status"] == "pending_approval"
    assert not erp.all("Warranty Claim") and not erp.all("Maintenance Visit") and not erp.all("Material Request")
    gw.decide("vikram", r["entry_id"], True)
    assert not erp.all("Warranty Claim")
    [mv] = erp.all("Maintenance Visit")
    assert "paid visit" in mv["purposes"][0]["description"] and "prevdoc_docname" not in mv["purposes"][0]
    assert erp.all("Material Request")[0]["items"][0]["item_code"] == "SERVO-MTR"


def test_rejected_out_of_warranty_writes_nothing(fake_erp):
    erp = _seeded(fake_erp)
    gw, _ = _gw(erp)
    r = _claim(gw, "ravi", "Machine 6")
    gw.decide("vikram", r["entry_id"], False)
    assert not any(erp.all(dt) for dt in ("Warranty Claim", "Maintenance Visit", "Material Request"))


def test_spare_reservation_becomes_material_request(fake_erp):
    erp = _seeded(fake_erp)
    gw, _ = _gw(erp)
    tb = Toolbox(gw)
    r = tb.call("kumar", "reserve_spares", {"item": "main seal", "qty": 1, "machine": "Machine 4"})
    tb.call("kumar", "confirm_entry", {"entry_id": r["entry_id"]})
    [mr] = erp.all("Material Request")
    assert mr["items"][0]["item_code"] == "SEAL-MAIN" and mr["items"][0]["warehouse"] == N.STORES
    assert "Moulding Machine 4" in mr["items"][0]["description"]
    # a refused reservation (more than stores has) writes nothing
    r = tb.call("kumar", "reserve_spares", {"item": "main seal", "qty": 5, "machine": "Machine 4"})
    assert r["status"] == "blocked" and len(erp.all("Material Request")) == 1


def test_breakdown_opens_downtime_and_restart_closes_it(fake_erp):
    erp = _seeded(fake_erp)
    gw, _ = _gw(erp)
    stories.play(gw, stories.find("night-breakdown"))
    [dt] = erp.all("Downtime Entry")
    assert dt["workstation"] == "Moulding Machine 4" and dt["stop_reason"] == "Machine malfunction"
    assert dt["operator"] == erp.first("Employee", [["first_name", "=", "Kumar"]])["name"]
    assert "Back in service, accepted by Arjun" in dt["remarks"] and " Open: " not in dt["remarks"]


def test_a_replay_of_the_same_stop_replaces_its_earlier_entry(fake_erp):
    erp = _seeded(fake_erp)
    for _ in range(2):   # story time: the same story played twice reports the same stop at the same minute
        gw, _ = _gw(erp)
        _say(gw, "ravi", "create_work_order", {"machine": "Machine 4", "problem": "servo motor not rotating"})
    [dt] = erp.all("Downtime Entry")
    assert "Replaces the entry an earlier run" in dt["remarks"]
    # one a person wrote at that minute is never touched (ERPNext then refuses the overlap, and the page shows it)
    erp.put("Downtime Entry", {"workstation": "Moulding Machine 6", "from_time": "2026-12-06 09:00:00", "remarks": "Work order by hand"})
    gw, _ = _gw(erp)
    _say(gw, "ravi", "create_work_order", {"machine": "Machine 6", "problem": "servo motor not rotating"})
    assert len([d for d in erp.all("Downtime Entry") if d["workstation"] == "Moulding Machine 6"]) == 2


def test_warranty_rule_reads_the_end_date_from_erpnext(fake_erp):
    erp = _seeded(fake_erp)
    # someone in the office corrected the warranty in ERPNext: M6's motor was extended, M4's has run out
    erp.put("Serial No", {"name": "SM-7702", "warranty_expiry_date": (NOW.date() + timedelta(days=30)).isoformat()})
    erp.put("Serial No", {"name": "SM-8841", "warranty_expiry_date": (NOW.date() - timedelta(days=1)).isoformat()})
    gw, _ = _gw(erp)
    assert _claim(gw, "ravi", "Machine 6")["status"] == "committed"
    assert erp.all("Warranty Claim")[0]["serial_no"] == "SM-7702"
    assert _claim(gw, "kumar", "Machine 4")["status"] == "pending_approval"


def test_without_the_link_the_plant_seed_decides():
    gw = Gateway(plant=Plant(now=NOW), clock=lambda: NOW)
    assert _claim(gw, "ravi", "Machine 4")["status"] == "committed"
    assert _claim(gw, "ravi", "Machine 6")["status"] == "pending_approval"


# ------------------------------------------------------------------ the real ERPNext
def test_story_writes_real_documents(real_erp):
    breakdown.seed(real_erp)
    gw = Gateway()
    lk = ErpLink(real_erp)
    lk.attach(gw)
    assert lk.connect()
    log = stories.play(gw, stories.find("servo-breakdown"))
    assert all(r["ok"] for r in log), [r for r in log if not r["ok"]]
    bad = [e for e in _erp_events(gw) if not e["ok"]]
    assert not bad, bad
    docs = {d["doctype"]: d for e in _erp_events(gw) for d in e["docs"]}
    assert set(docs) == {"Downtime Entry", "Warranty Claim", "Maintenance Visit", "Material Request"}
    wc = real_erp.get("Warranty Claim", docs["Warranty Claim"]["name"])
    assert wc["serial_no"] == "SM-8841" and wc["status"] == "Open" and wc["warranty_amc_status"] == "Under Warranty"
    mv = real_erp.get("Maintenance Visit", docs["Maintenance Visit"]["name"])
    assert mv["maintenance_type"] == "Breakdown" and mv["purposes"][0]["prevdoc_docname"] == wc["name"]
    assert mv["mntc_date"] == (date.today() + timedelta(days=1)).isoformat()
    mr = real_erp.get("Material Request", docs["Material Request"]["name"])
    assert mr["docstatus"] == 1 and mr["items"][0]["item_code"] == "SERVO-MTR" and mr["items"][0]["warehouse"] == N.STORES
    dt = real_erp.get("Downtime Entry", docs["Downtime Entry"]["name"])
    assert dt["workstation"] == "Moulding Machine 4"
