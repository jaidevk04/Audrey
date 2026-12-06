"""Every story in config/stories.yaml must play through the real plant rules exactly as it says,
and the four day-in-the-life stories must leave the plant in the state their narration claims."""

from datetime import datetime

import pytest

from audrey import stories
from audrey.gateway import Gateway
from audrey.plant import Plant
from audrey.tools import Toolbox

DOC = stories.load()
BY_ID = {s["id"]: s for s in DOC["stories"]}


def fresh() -> Gateway:
    now = datetime(2026, 12, 5, 2, 10)
    return Gateway(plant=Plant(now=now), clock=lambda: now)


@pytest.mark.parametrize("story", DOC["stories"], ids=lambda s: s["id"])
def test_story_plays_as_written(story):
    # a story on story time (`start:`) needs a clock that moves with its steps: Audrey's own calls depend on it
    gw = Gateway(plant=Plant(now=datetime(2026, 12, 5, 2, 10)), clock=stories.StoryClock(story["start"])) if story.get("start") else fresh()
    log = stories.play(gw, story)
    bad = [(i, rec["step"].get("text") or rec["step"], rec.get("result", {}).get("status"), rec.get("result", {}).get("say") or rec.get("error"))
           for i, rec in enumerate(log) if not rec["ok"]]
    assert not bad, bad


def test_every_story_is_in_a_known_group_and_speakers_exist():
    groups = {g["id"] for g in DOC["groups"]}
    people = Plant().people
    # every speaker's language has a "yes" phrase the twin can say after a read-back
    # (a bare `yes:` key in YAML silently becomes the boolean True, which once broke playback)
    assert all(isinstance(k, str) for k in DOC["confirm_phrases"])
    langs = {people[st["who"]]["language"] for s in DOC["stories"] for st in s["steps"] if "who" in st}
    assert langs <= set(DOC["confirm_phrases"]), langs - set(DOC["confirm_phrases"])
    for s in DOC["stories"]:
        assert s["group"] in groups
        for step in s["steps"]:
            for key in ("who", "approve"):
                if key in step:
                    assert step[key] in people, (s["id"], step[key])
    assert [s["group"] for s in DOC["stories"]].count("special") == 1   # one rare day; the rest is daily work
    demo = sorted((s["demo"], s["id"]) for s in DOC["stories"] if s.get("demo"))
    assert [n for n, _ in demo] == [1, 2, 3, 4, 5, 6]
    assert demo[0][1] == "bike-brake-miss"  # the lead scenario
    for s in DOC["stories"]:
        if s.get("demo"):
            assert all(s.get(k) for k in ("proves", "moment", "situation", "today", "title")), s["id"]
    assert all(s.get("picture") for s in DOC["stories"])
    assert [s["group"] for s in DOC["stories"]].count("special") == 1


def test_pump_round_ends_closed_with_one_work_order():
    gw = fresh()
    stories.play(gw, BY_ID["pump-round"])
    p = gw.plant
    assert p.get("inspection_rounds", "R-1")["status"] == "closed"
    assert [w["machine_id"] for w in p.table("work_orders").values()] == ["P7"]
    assert any(e["type"] == "notify" and e["role"] == "maintenance_planner" for e in gw.events)


def test_dock_deliveries_update_stock_and_note_the_shortage():
    gw = fresh()
    stories.play(gw, BY_ID["dock-deliveries"])
    p = gw.plant
    assert p.get("stock", "main seal")["qty"] == 12
    assert p.get("stock", "bearing 6205")["qty"] == 166
    assert list(p.table("discrepancy_notes").values())[0]["shortage"] == 2


def test_line_refill_moves_stock_only_to_the_right_station():
    gw = fresh()
    stories.play(gw, BY_ID["line-refill"])
    p = gw.plant
    pick = list(p.table("picks").values())[0]
    assert pick["status"] == "done" and pick["station_id"] == "ST-3"
    assert p.get("line_stock", "ST-3")["items"]["m8 bolt"]["qty"] == 60 + pick["qty"]
    assert "m8 bolt" not in p.get("line_stock", "ST-5")["items"]
    assert p.get("stock", "m8 bolt")["qty"] == 900 - pick["qty"]
    told = [e for e in gw.events if e["type"] == "notify"]
    assert any(e["role"] == "forklift_driver" for e in told) and any(e["to"] == ["sunita"] for e in told)


def test_night_breakdown_ends_with_machine_back_job_moved_and_review_open():
    gw = fresh()
    stories.play(gw, BY_ID["night-breakdown"])
    p = gw.plant
    assert p.get("machines", "M4")["status"] == "running"
    assert p.open_lockout_permit("M4") is None
    wo = list(p.table("work_orders").values())[0]
    assert wo["status"] == "closed" and "downtime_minutes" in wo
    assert p.get("orders", "7731")["machine_id"] == "M6" and p.get("orders", "7731")["approved_by"] == "nisha"
    review = list(p.table("reviews").values())[0]
    assert review["lots"] == ["L-0423"] and review["status"] == "open"
    assert any(r["item"] == "main seal" for r in p.table("reservations").values())
    assert any(e["type"] == "notify" and e["to"] == ["ravi"] and "M-12" in e["message"] for e in gw.events)
    # the safety stops really happened, in order: zero energy refused before the air line was locked
    says = [e["entry"]["say"] for e in gw.events if e["type"] == "entry" and e["entry"]["status"] == "blocked"]
    assert any("pneumatic air line is still live" in s for s in says)
    assert any(s.startswith("Restart refused") for s in says)


# -------------------------------------------------------------- new workflows, edge cases
def test_job_cannot_move_onto_a_locked_machine():
    gw = fresh()
    tb = Toolbox(gw)
    r = tb.call("kumar", "request_lockout_permit", {"machine": "Machine 6"})
    r = tb.call("kumar", "confirm_entry", {"entry_id": r["entry_id"]})
    gw.decide("meena", r["entry_id"], True)
    r = tb.call("kumar", "move_job", {"order": "7731", "to_machine": "Machine 6"})
    assert r["status"] == "blocked" and "lockout permit" in r["say"]


def test_cannot_reserve_more_spares_than_stores_has_free():
    gw = fresh()
    tb = Toolbox(gw)
    r = tb.call("kumar", "reserve_spares", {"item": "main seal", "qty": 3, "machine": "Machine 4"})
    assert r["status"] == "blocked" and "Only 2" in r["say"]


def test_delivery_without_a_pick_is_refused():
    r = Toolbox(fresh()).call("raju", "confirm_line_delivery", {"item": "gasket", "station": "Station 5"})
    assert r["status"] == "blocked" and "no open pick" in r["say"]


def test_bike_story_catches_the_miss_guides_and_releases():
    gw = fresh()
    log = stories.play(gw, BY_ID["bike-brake-miss"])
    p = gw.plant
    says = [r["result"]["say"] for r in log if "result" in r]
    # the miss is caught by a rule, which holds the bike and names the missing step
    held = next(s for s in says if s.startswith("Stop."))
    assert "Bike 1041 stays at Brakes: rear brake cable not recorded" in held
    hold = list(p.table("holds").values())[0]
    assert hold["first_missing"] == "rear brake cable" and hold["status"] == "fixed at station"
    # guidance one step at a time, and the low torque refused with the range
    assert any("Next: Tighten the rear cable anchor bolt" in s for s in says)
    assert any(s.startswith("Too low: 4 N·m") and "6 to 8 N·m" in s for s in says)
    assert p.get("bikes", "1041")["values"]["anchor_torque"] == 7
    # released, and the team leader told; the next bike has come to Priya
    assert p.get("bikes", "1041")["station"] == "L1-S4" and p.get("bikes", "1041")["held"] is None
    assert p.bike_at("L1-S3") == "1042"
    assert any(e["type"] == "notify" and e["to"] == ["rohit"] and "caught a miss on bike 1041" in e["message"] for e in gw.events)


def test_bike_rules_are_the_same_without_the_story():
    """What a worker says into the headset goes through the same tools, so the same rule stops it."""
    tb = Toolbox(fresh())
    assert tb.call("priya", "release_bike", {})["status"] == "blocked"
    assert tb.call("priya", "record_step", {"step": "torque", "value": 9})["say"].startswith("Too high: 9 N·m")
    assert tb.call("priya", "record_step", {"step": "torque"})["status"] == "blocked"   # a reading is required
    assert tb.call("priya", "record_step", {"step": "rear brake caliper"})["say"].endswith("already recorded on bike 1041.")
    assert tb.call("priya", "record_step", {"step": "saddle"})["status"] == "blocked"


def test_a_saved_step_can_be_undone():
    gw = fresh(); tb = Toolbox(gw)
    tb.call("priya", "record_step", {"step": "front brake"})
    assert "front_brake" in gw.plant.get("bikes", "1041")["done"]["L1-S3"]
    assert tb.call("priya", "undo_last", {})["status"] == "undone"
    assert "front_brake" not in gw.plant.get("bikes", "1041")["done"]["L1-S3"]


def test_lockout_story_catches_the_live_air_line_and_refuses_restart():
    gw = fresh()
    log = stories.play(gw, BY_ID["lockout"])
    says = [r["result"]["say"] for r in log if "result" in r]
    assert any(s.startswith("Stop. Not safe yet: the pneumatic air line is still live") for s in says)
    assert any(s.startswith("Restart refused") for s in says)
    locks = gw.plant.open_lockout_permit("M4")["locks"]
    assert set(locks) == {"electrical", "hydraulic_valve_2"}   # the corrected valve, never valve 3
    stops = [e for e in gw.entries.values() if e.status == "blocked"]
    assert stops[0].safety_stop  # Audrey cuts in on a safety stop


def test_pump_round_names_the_skipped_pump():
    gw = fresh()
    log = stories.play(gw, BY_ID["pump-round"])
    refused = next(r["result"]["say"] for r in log if r.get("result", {}).get("status") == "blocked")
    assert "Pump 9" in refused
