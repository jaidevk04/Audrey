"""The full demo ("One morning at Audrey Motors"): every chapter plays through the real plant rules, each is on an
area page, the chapters stay off the job cards, and the recap's endpoint starts a clean session."""

from fastapi.testclient import TestClient

from audrey import stories
from audrey.gateway import Gateway

AREAS = {"line-1", "line-2", "moulding", "pump-house", "tank", "dock", "office"}


def test_every_chapter_plays_through_the_rules():
    doc = stories.load()
    chapters = doc["demo"]["chapters"]
    assert len(chapters) == 7
    for ch in chapters:
        s = stories.find(ch["story"], doc)
        assert s and s["group"] == "demo" and s["area"] in AREAS and ch["shows"]
        log = stories.play(Gateway(clock=stories.StoryClock(s.get("start", "09:00"))), s, doc.get("confirm_phrases"))
        assert all(r["ok"] for r in log), (s["id"], [r for r in log if not r["ok"]])


def test_safety_stops_and_camera_happen_where_the_demo_says():
    doc = stories.load()

    def run(i):
        g = Gateway(clock=stories.StoryClock())
        stories.play(g, stories.find(i, doc), doc.get("confirm_phrases"))
        return g
    tank = run("demo-6-tank")
    assert [e.status for e in tank.entries.values()] == ["blocked", "committed"]
    dock = run("demo-2-dock")
    assert [[x["shot"] for x in e["seen_all"]] for e in dock.events if e["type"] == "understood"] == [["dock-invoice-7719", "dock-damaged-boxes"]]


def test_demo_start_counts_from_zero():
    from audrey.server import app, hub
    hub.session["sentences"] = 5
    hub.erp_log.append({"story": "x", "docs": []})
    r = TestClient(app).post("/api/demo/start").json()
    assert r == {"ok": True, "chapters": 7}
    assert hub.session["sentences"] == 0 and hub.erp_log == []
