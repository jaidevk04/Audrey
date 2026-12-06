"""The camera's bookkeeping: shots exist for each area, the gateway records what a worker's camera shows, and a
request made while it is on carries that in its 'understood' event (the Timeline's "Seen" step).

What Gemini reads from a frame is checked by scripts/camera_smoke.py against a live server (needs a key)."""

from fastapi.testclient import TestClient

from audrey import camera
from audrey.gateway import Gateway


def _seen_on(gw, speaker):
    return [e.get("seen") for e in gw.events if e["type"] == "understood" and e["speaker"] == speaker]


def test_shots_are_drawn_for_each_area():
    assert {s["area"] for s in camera.SHOTS} >= {"dock", "moulding", "line-1", "line-2", "pump-house", "tank", "office"}
    listed = camera.shots()
    assert len(listed) == len(camera.SHOTS), "run scripts/make_camera_shots.py"
    assert all(s["url"].startswith("/static/camera/") for s in listed)
    assert {s["id"] for s in camera.shots("tank")} == {"tank-gas-detector", "tank-gas-low-o2"}


def test_request_made_with_the_camera_on_records_what_it_showed():
    gw = Gateway()
    gw.camera("suresh", "sim", "tank-gas-low-o2")
    gw.propose("suresh", "request_confined_entry", {"space_id": "Tank 2", "oxygen_pct": 18.9, "h2s_ppm": 2})
    seen = _seen_on(gw, "suresh")[-1]
    assert seen["shot"] == "tank-gas-low-o2" and "18.9" in seen["shows"]
    assert [e for e in gw.events if e["type"] == "camera"][-1]["source"] == "sim"


def test_webcam_then_off():
    gw = Gateway()
    gw.camera("imran", "webcam")
    assert gw.seen("imran") == {"source": "webcam", "shot": None, "what": "their phone camera", "shows": None}
    gw.camera("imran", "off")
    assert gw.seen("imran") is None
    gw.propose("imran", "record_goods_receipt", {"invoice_no": "7719", "item": "bearing 6205", "received_qty": 50, "damaged_qty": 0})
    assert _seen_on(gw, "imran")[-1] is None


def test_camera_endpoint_lists_an_areas_shots():
    from audrey.server import app
    r = TestClient(app).get("/api/camera", params={"area": "moulding"}).json()
    assert {s["id"] for s in r["shots"]} == {"moulding-servo-plate", "moulding-lockout-board"}


def test_recorded_camera_job_reads_the_meter_and_the_rules_decide():
    """tank-camera-gas: the low-oxygen picture is refused, the good one goes to the safety officer, and each request
    records the picture it was made with."""
    from audrey import stories
    gw = Gateway(clock=stories.StoryClock())
    log = stories.play(gw, stories.find("tank-camera-gas"), stories.load().get("confirm_phrases"))
    assert all(r["ok"] for r in log), [r for r in log if not r["ok"]]
    seen = [(e.get("seen") or {}).get("shot") for e in gw.events if e["type"] == "understood"]
    assert seen == ["tank-gas-low-o2", "tank-gas-detector"]
    assert [e.status for e in gw.entries.values()] == ["blocked", "committed"]
    assert gw.seen("suresh") is None                       # the job turns the camera off at the end


def test_unknown_shot_fails_the_step():
    from audrey import stories
    log = stories.play(Gateway(), {"steps": [{"camera": "no-such-shot", "who": "suresh"}]})
    assert not log[0]["ok"]
