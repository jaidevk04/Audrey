"""Demo step 3, Line 1: torque readings become Quality Inspections, a held bike a Non Conformance.

FakeErp tests need no ERPNext. ``test_brake_miss_story_in_erpnext`` plays the lead story through the
real gateway against the ERPNext in .env (``ERP_TEST=1``; run ``scripts/erp_seed.py`` first).
"""

from datetime import datetime

from audrey import stories
from audrey.erp.link import ErpLink
from audrey.erp.modules import line
from audrey.gateway import Gateway
from audrey.plant import Plant


def _seeded(fake):
    """What the seed leaves in ERPNext that the handlers look up: the build order and its Brakes Job Card."""
    wo = fake.put("Work Order", {"description": line.BUILD_ORDER, "docstatus": 1})
    fake.put("Job Card", {"work_order": wo["name"], "operation": "L1 Brakes", "docstatus": 0})
    return fake


def _gw(erp):
    now = datetime(2026, 12, 5, 2, 10)
    gw = Gateway(plant=Plant(now=now), clock=lambda: now)
    lk = ErpLink(erp)
    lk.attach(gw)
    assert lk.connect()
    return gw, lk


def _to_torque(gw):
    """Priya at Brakes, bike 1041: every step before the torque is on record."""
    for step in ("front brake", "rear brake cable", "anchor bolt"):
        assert gw.propose("priya", "record_step", {"step": step}).status == "committed"


def _erp_events(gw):
    return [e for e in gw.events if e["type"] == "erp"]


def test_torque_in_range_is_an_accepted_inspection(fake_erp):
    gw, lk = _gw(_seeded(fake_erp))
    _to_torque(gw)
    e = gw.propose("priya", "record_step", {"step": "anchor bolt torque", "value": 7})
    assert e.status == "committed"
    [qi] = fake_erp.all("Quality Inspection")
    assert qi["status"] == "Accepted" and qi["docstatus"] == 1 and qi["item_serial_no"] == "1041"
    assert qi["reference_type"] == "Job Card" and qi["inspection_type"] == "In Process"
    assert qi["readings"][0]["reading_1"] == "7" and qi["readings"][0]["min_value"] == 6
    ev = _erp_events(gw)[-1]
    assert ev["ok"] and "accepted" in ev["docs"][0]["what"] and "1041" in ev["docs"][0]["what"]
    # steps without a reading write nothing to ERPNext
    assert len(fake_erp.all("Quality Inspection")) == 1


def test_torque_out_of_range_is_a_rejected_inspection_and_nothing_on_the_bike(fake_erp):
    gw, _ = _gw(_seeded(fake_erp))
    _to_torque(gw)
    e = gw.propose("priya", "record_step", {"step": "anchor bolt torque", "value": 4})
    assert e.status == "blocked" and "torque-too-low" in e.rules_fired
    [qi] = fake_erp.all("Quality Inspection")
    assert qi["status"] == "Rejected" and qi["readings"][0]["status"] == "Rejected" and qi["item_serial_no"] == "1041"
    assert "Too low" in qi["remarks"]
    assert "anchor_torque" not in gw.plant.get("bikes", "1041")["done"]["L1-S3"]   # the plant record is unchanged


def test_other_refusals_write_nothing(fake_erp):
    gw, _ = _gw(_seeded(fake_erp))
    assert gw.propose("priya", "record_step", {"step": "anchor bolt torque"}).status == "blocked"   # no reading said
    assert gw.propose("asha", "record_step", {"step": "front wheel"}).status == "blocked"            # wrong station
    assert not fake_erp.all("Quality Inspection") and not fake_erp.all("Non Conformance")


def test_held_bike_is_a_non_conformance_resolved_on_release(fake_erp):
    gw, lk = _gw(_seeded(fake_erp))
    gw.propose("priya", "record_step", {"step": "front brake"})
    held = gw.propose("priya", "release_bike", {})
    assert held.status == "blocked"
    [nc] = fake_erp.all("Non Conformance")
    assert nc["status"] == "Open" and nc["procedure"] == line.PROCEDURE
    assert nc["subject"].startswith("Bike 1041 held at Brakes: rear brake cable not recorded")
    assert gw.propose("priya", "release_bike", {}).status == "blocked"   # asked again: still one hold, one NC
    assert len(fake_erp.all("Non Conformance")) == 1

    _done = [gw.propose("priya", "record_step", {"step": s}) for s in ("rear brake cable", "anchor bolt")]
    gw.propose("priya", "record_step", {"step": "torque", "value": 7})
    out = gw.propose("priya", "release_bike", {})
    gw.confirm("priya", out.id) if out.status == "read_back" else None
    assert gw.entries[out.id].status == "committed"
    nc = fake_erp.get("Non Conformance", nc["name"])
    assert nc["status"] == "Resolved" and "Chain and gears" in nc["corrective_action"] and "Priya" in nc["corrective_action"]
    ev = _erp_events(gw)[-1]
    assert ev["kind"] == "release_bike" and "resolved" in ev["docs"][0]["what"]

    u = gw.undo("priya", out.id)                         # the release is undone: the bike is held again
    assert not isinstance(u, dict), u
    assert fake_erp.get("Non Conformance", nc["name"])["status"] == "Open"


def test_brake_miss_story_in_erpnext(real_erp):
    gw, lk = _gw(real_erp)
    started = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    log = stories.play(gw, stories.find("bike-brake-miss"))
    assert all(r["ok"] for r in log), [r for r in log if not r["ok"]]
    bad = [e for e in _erp_events(gw) if not e["ok"]]
    assert not bad, bad
    docs = [d for ds in lk.docs.values() for d in ds]
    qis = [real_erp.get("Quality Inspection", d["name"]) for d in docs if d["doctype"] == "Quality Inspection"]
    assert [(q["status"], q["readings"][0]["reading_1"], q["docstatus"]) for q in qis] == [("Rejected", "4", 1), ("Accepted", "7", 1)]
    assert all(q["item_serial_no"] == "1041" and q["reference_type"] == "Job Card" and q["creation"] >= started for q in qis)
    assert real_erp.get("Job Card", qis[0]["reference_name"])["operation"] == "L1 Brakes"
    [nc] = [real_erp.get("Non Conformance", d["name"]) for d in docs if d["doctype"] == "Non Conformance"][:1]
    assert nc["status"] == "Resolved" and "1041" in nc["subject"]
    print("\n" + "\n".join(f"{d['doctype']} {d['name']}: {d['what']}  {d['url']}" for d in docs))
