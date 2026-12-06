"""The recorded simulations (/s/<id>): every demo scenario records end to end through the real rules,
and its Agent Activity says what the plant did, in time order, with the right status colours."""

from audrey import simulate, stories

DEMOS = [s["id"] for s in stories.load()["stories"] if s.get("demo")]


def kinds(rec):
    return [(s["kind"], s["status"], s.get("resolve", {}).get("status")) for s in rec["steps"]]


def test_every_demo_records_in_time_order():
    for sid in DEMOS:
        rec = simulate.record(sid)
        assert rec["duration"] > 0 and rec["lines"] and rec["steps"], sid
        assert [s["t"] for s in rec["steps"]] == sorted(s["t"] for s in rec["steps"]), sid
        assert [l["t"] for l in rec["lines"]] == sorted(l["t"] for l in rec["lines"]), sid
        assert all(0 <= s["t"] <= rec["duration"] for s in rec["snapshots"]), sid
        assert set(rec["cast"]) <= set(rec["people"]), sid


def test_bike_miss_is_refused_then_released():
    k = kinds(simulate.record("bike-brake-miss"))
    assert ("Decision made", "rejected", None) in k            # "next bike" refused while the cable is missing
    assert k[-2:] == [("Decision made", "approved", None), ("Written", "approved", None)]   # released at the end


def test_lockout_shows_approval_readback_and_safety_stop():
    rec = simulate.record("lockout")
    k = kinds(rec)
    assert ("Decision made", "pending", "approved") in k       # the permit needs Meena
    assert ("Approval sent", "pending", "approved") in k
    assert ("Approval received", "approved", None) in k
    assert ("Dictated back", "pending", "approved") in k       # read back, then Kumar said yes
    assert ("Revised", "revised", None) in k                   # "valve 3... no, valve 2"
    assert any(s.get("safety") and s["status"] == "rejected" for s in rec["steps"])


def test_decisions_land_after_the_words_and_before_audreys_reply():
    rec = simulate.record("bike-brake-miss")
    refused = next(s for s in rec["steps"] if s["status"] == "rejected")
    said = max(l["t"] for l in rec["lines"] if l["who"] == "worker" and l["t"] < refused["t"])
    reply = min(l["t"] for l in rec["lines"] if l["who"] == "audrey" and l["t"] > said)
    assert said < refused["t"] < reply
    # and the 3D scene has the bike held by the time Audrey answers
    snap = [s for s in rec["snapshots"] if s["t"] <= reply][-1]
    assert snap["plant"]["bikes"]["1041"].get("held")
