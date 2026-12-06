"""Stories (config/stories.yaml): played headless by the tests, and live by the server's runner.

A story is a list of steps. `beats()` turns one step into what happens, in order: what the worker
says, what Audrey says back, what an approver decides. Both the tests (`play`) and the runner use
it, so a story behaves the same in a test, on the scenario page, and when a person says the same
words into a headset (all three go through the same tools and plant rules).
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timedelta
from pathlib import Path
from typing import Iterator

import yaml

from .gateway import Gateway
from .tools import Toolbox

STORIES_PATH = Path(__file__).resolve().parents[2] / "config" / "stories.yaml"
REPLAY_DIR = Path(__file__).resolve().parents[2] / "replay"


class StoryClock:
    """Story time. A note that starts with a time ("02:10 · ...") sets the clock; every other step moves it
    on a minute. Replies then come out the same on every run (so cached replay audio always matches),
    and durations read as they would on the night ("downtime 175 minutes", not "2 minutes")."""

    def __init__(self, start: str = "09:00"):
        h, m = map(int, start.split(":"))
        self.t = datetime.now().replace(hour=h, minute=m, second=0, microsecond=0)

    def __call__(self) -> datetime:
        return self.t

    def advance(self, step: dict) -> None:
        m = re.match(r"^(\d{1,2}):(\d{2})\b", step.get("note", ""))
        if m:
            nt = self.t.replace(hour=int(m[1]), minute=int(m[2]))
            self.t = nt if nt >= self.t else nt + timedelta(days=1)
        else:
            self.t += timedelta(minutes=1)


def replay_key(who: str, speaker: str, text: str) -> str:
    return hashlib.sha1(f"{who}|{speaker}|{text}".encode()).hexdigest()[:16]


_replay_cache: dict | None = None


def replay(who: str, speaker: str, text: str) -> dict | None:
    """Cached spoken version of a line: {'spoken', 'audio', 'seconds'}, made once by scripts/make_replay.py."""
    global _replay_cache
    if _replay_cache is None:
        f = REPLAY_DIR / "index.json"
        _replay_cache = json.loads(f.read_text()) if f.exists() else {}
    return _replay_cache.get(replay_key(who, speaker, text))


def load(path: Path | str = STORIES_PATH) -> dict:
    return yaml.safe_load(Path(path).read_text())


def find(story_id: str, doc: dict | None = None) -> dict | None:
    return next((s for s in (doc or load())["stories"] if s["id"] == story_id), None)


def beats(gw: Gateway, step: dict, ctx: dict, confirm_phrases: dict[str, str] | None = None) -> Iterator[dict]:
    """Do one story step, yielding each beat as it happens. ctx carries the last tool result between steps."""
    tb = Toolbox(gw)
    mark, ctx["mark"] = ctx.get("mark", 0), len(gw.events)      # what has happened since the step before this one
    if "watch" in step:
        # Nobody spoke: time passed, and the plant's own watcher (missed check-ins, stale approvals) found something.
        # Audrey speaks first, to the person it concerns.
        gw.watch()
        raised = [ev for ev in gw.events[mark:] if ev["type"] == "notify" and ev.get("role") is None and not ev.get("entry_id")]
        if not raised:
            yield {"kind": "error", "text": "nothing was due for Audrey to raise"}
            return
        for ev in raised:
            for person in ev["to"]:
                yield {"kind": "audrey", "who": person, "text": ev["message"], "status": None, "notice": True, "first": True}
        return
    if "office" in step:
        # Someone in the office changed a record in ERPNext and nobody on the floor said a word. Audrey saw it
        # (audrey/erp/modules/stock_watch.py) and speaks first: to the station, and to whoever must act.
        from .erp.modules.stock_watch import office_step
        ctx["last"] = office_step(gw, step)
        raised = [ev for ev in gw.events[mark:] if ev["type"] == "notify" and ev.get("role") in (None, "forklift_driver")]
        if not raised:
            yield {"kind": "error", "text": "nothing was due for Audrey to raise"}
            return
        for ev in raised:
            for person in ev["to"]:
                yield {"kind": "audrey", "who": person, "text": ev["message"], "status": None, "notice": True, "first": True}
        return
    if "camera" in step:
        # The worker points their phone camera at something ({camera: <shot id>, who: ...}; {camera: off} stops it).
        # The same call the live headset makes, so the next request records what the camera showed ("Seen").
        shot = step["camera"]
        gw.camera(step["who"], "off" if shot == "off" else "sim", None if shot == "off" else shot)
        seen = gw.seen(step["who"])
        yield {"kind": "camera", "who": step["who"], "shot": None if shot == "off" else shot,
               "text": (seen or {}).get("shows") or "camera off"}
        return
    if "note" in step:
        yield {"kind": "note", "text": step["note"]}
        return
    if "approve" in step:
        waiting = gw.pending_approvals()
        if not waiting:
            # the approver may already have answered elsewhere (in ERPNext's desk) while the story waited
            done = next((ev for ev in reversed(gw.events[mark:]) if ev["type"] == "decided" and ev["approver"] == step["approve"]), None)
            if done:
                entry = gw.entries[done["entry_id"]]
                yield {"kind": "approval", "who": step["approve"], "status": entry.status, "say": entry.say}
                yield {"kind": "audrey", "who": entry.speaker, "text": entry.say, "status": entry.status, "notice": True}
                return
            yield {"kind": "error", "text": "nothing waiting for approval"}
            return
        entry = gw.decide(step["approve"], waiting[0].id, step.get("yes", True))
        yield {"kind": "approval", "who": step["approve"], "status": entry.status, "say": entry.say}
        # the approver answered on their phone; Audrey tells the worker who asked
        yield {"kind": "audrey", "who": entry.speaker, "text": entry.say, "status": entry.status, "notice": True}
        return
    who = step["who"]
    yield {"kind": "worker", "who": who, "text": step["text"]}
    if "revise" in step:
        r = tb.call(who, "revise_entry", {"entry_id": (ctx.get("last") or {}).get("entry_id", ""), "changes": step["revise"]})
    else:
        r = tb.call(who, step["tool"], step.get("args", {}))
    ctx["last"] = r
    yield {"kind": "audrey", "who": who, "text": r.get("say", ""), "status": r.get("status"), "interrupt": bool(r.get("safety_stop"))}
    if r.get("status") == "read_back" and step.get("confirm", True):  # the worker hears the read-back and says yes (confirm: false = they do not; the next step corrects it)
        lang = gw.plant.people[who].get("language", "")
        yield {"kind": "worker", "who": who, "text": (confirm_phrases or {}).get(lang, "Yes, correct.")}
        r = tb.call(who, "confirm_entry", {"entry_id": r["entry_id"]})
        ctx["last"] = r
        yield {"kind": "audrey", "who": who, "text": r.get("say", ""), "status": r.get("status")}


def play(gw: Gateway, story: dict, confirm_phrases: dict[str, str] | None = None) -> list[dict]:
    """Run every step of one story. Returns one record per step: the step, the result, and whether it met `expect`."""
    log, ctx = [], {}
    for step in story["steps"]:
        if hasattr(gw.clock, "advance"):       # on story time, the clock moves with the steps (as the runner does)
            gw.clock.advance(step)
        out = list(beats(gw, step, ctx, confirm_phrases))
        last = next((b for b in out if b["kind"] == "approval"), out[-1])
        if last["kind"] == "camera":
            seen = gw.seen(step["who"]) or {}
            log.append({"step": step, "ok": step["camera"] == "off" or seen.get("shot") == step["camera"]})   # an unknown shot fails here
        elif last["kind"] == "note" or "watch" in step and last["kind"] == "audrey":
            log.append({"step": step, "ok": True})
        elif "office" in step and last["kind"] == "audrey":
            want = step.get("expect")
            log.append({"step": step, "result": ctx["last"], "ok": want is None or ctx["last"].get("status") == want})
        elif last["kind"] == "error":
            log.append({"step": step, "ok": False, "error": last["text"]})
        elif last["kind"] == "approval":
            log.append({"step": step, "result": {"status": last["status"], "say": last["say"]},
                        "ok": last["status"] in ("committed", "rejected")})
        else:
            r = ctx["last"]
            want = step.get("expect")
            log.append({"step": step, "result": r, "ok": want is None or r.get("status") == want})
    return log
