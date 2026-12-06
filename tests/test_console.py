"""Saying scenario 1's lines through the demo console (POST /api/tool, as the worker page does)
gives the same result as playing the story: the same rule stops the bike, the same records are
written, the same person is told. Nothing in the bike scenario is scripted."""

from fastapi.testclient import TestClient

from audrey import stories
from audrey.gateway import Gateway
from audrey.server import app, hub


def test_demo_console_gives_the_same_result_as_the_story():
    story = stories.find("bike-brake-miss")
    played = Gateway()
    stories.play(played, story)

    with TestClient(app) as c:
        c.post("/api/reset")
        last = None
        for step in story["steps"]:
            if "tool" not in step:
                continue
            r = c.post("/api/tool", json={"speaker": step["who"], "name": step["tool"], "args": step.get("args", {})}).json()
            if r["status"] == "read_back":
                r = c.post("/api/tool", json={"speaker": step["who"], "name": "confirm_entry", "args": {"entry_id": r["entry_id"]}}).json()
            assert r["status"] == step["expect"], (step["text"], r)
            last = r
        console = hub.gw
        state = c.get("/api/state").json()

    assert last["status"] == "committed"
    assert console.plant.table("bikes") == played.plant.table("bikes")
    strip = lambda h: {k: {f: v for f, v in x.items() if f not in ("at", "closed_at")} for k, x in h.items()}
    assert strip(console.plant.table("holds")) == strip(played.plant.table("holds"))
    told = lambda gw: sorted((tuple(e["to"]), e["message"]) for e in gw.events if e["type"] == "notify")
    assert told(console) == told(played)
    # and the page has what it needs for the chain: every sentence understood, looked up, rule-checked
    kinds = [e["type"] for e in state["events"]]
    assert kinds.count("understood") == kinds.count("rules") == 7
    assert any(e["type"] == "rules" and not e["passed"] and "rear brake cable not recorded" in e["reason"] for e in state["events"])
