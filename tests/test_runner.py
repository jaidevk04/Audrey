"""The server-side story runner: Play / Pause / Step / Restart, and the events the pages are built from."""

import asyncio

import pytest

from audrey import runner as runner_mod
from audrey.gateway import Gateway
from audrey.plant import Plant
from audrey.runner import Runner


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    monkeypatch.setattr(runner_mod, "PACE", {k: 0 for k in runner_mod.PACE})


class Box:
    """Stands in for the server hub: a gateway that Restart replaces."""

    def __init__(self):
        self.reset()

    def reset(self, clock=None):
        self.gw = Gateway(plant=Plant(), **({"clock": clock} if clock else {}))


async def wait_done(r: Runner, timeout=5):
    for _ in range(int(timeout / 0.01)):
        if r.status == "done":
            return
        await asyncio.sleep(0.01)
    raise AssertionError(f"runner stuck at step {r.step} ({r.status})")


def test_play_runs_the_bike_story_to_the_end_and_reports_everything():
    async def go():
        box = Box(); r = Runner(lambda: box.gw, box.reset)
        await r.control("play", "bike-brake-miss")
        await wait_done(r)
        ev = box.gw.events
        kinds = [e["type"] for e in ev]
        said = [(e["who"], e["text"]) for e in ev if e["type"] == "utterance"]
        assert said[0] == ("worker", "Front brake fit ho gaya.")
        stop = next(e for e in ev if e["type"] == "utterance" and e["who"] == "audrey"
                    and e["english"].startswith("Stop. Bike 1041 stays at Brakes: rear brake cable not recorded"))
        # spoken to Priya in her language, with the cached recording, when the replay cache has it
        if stop.get("audio"):
            assert stop["text"].startswith("Ruko") and stop["audio"].startswith("/replay/audio/")
        # the worker is heard before the rule decides, and Audrey speaks after it
        first_block = next(i for i, e in enumerate(ev) if e["type"] == "entry" and e["entry"]["status"] == "blocked")
        heard = max(i for i, e in enumerate(ev[:first_block]) if e["type"] == "utterance" and e["who"] == "worker")
        spoke = next(i for i, e in enumerate(ev) if i > first_block and e["type"] == "utterance" and e["who"] == "audrey")
        assert heard < first_block < spoke
        states = [e["state"] for e in ev if e["type"] == "voice"]
        assert states[:4] == ["listening", "thinking", "speaking", "waiting"]
        assert "story" in kinds and r.history["bike-brake-miss"] == "done"
        assert box.gw.plant.get("bikes", "1041")["station"] == "L1-S4"
    asyncio.run(go())


def test_step_does_one_step_and_pause_stops():
    async def go():
        box = Box(); r = Runner(lambda: box.gw, box.reset)
        await r.control("restart", "bike-brake-miss")
        assert r.status == "paused" and r.step == 0
        await r.control("step")            # the opening note
        await r.control("step")            # Priya: front brake fitted
        assert r.step == 2 and "front_brake" in box.gw.plant.get("bikes", "1041")["done"]["L1-S3"]
        assert r.status == "paused"
        await r.control("restart")         # back to the seed: a fresh plant
        assert r.step == 0 and "front_brake" not in box.gw.plant.get("bikes", "1041")["done"]["L1-S3"]
    asyncio.run(go())


def test_every_story_plays_through_the_runner():
    async def go():
        from audrey import stories
        for s in stories.load()["stories"]:
            box = Box(); r = Runner(lambda: box.gw, box.reset)
            await r.control("play", s["id"])
            await wait_done(r)
    asyncio.run(go())
