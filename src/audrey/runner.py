"""Plays a story live on the server, with Play / Pause / Step / Restart, in one of two modes:
  agents    Gemini agents play the job from its brief and decide every line themselves (agents.py)
  recorded  the story's written steps, beat by beat (the fallback without a Gemini key)

Everything a scenario page shows comes from events this emits (and the gateway's own events):
  story   {story, status, step, total, note?}      where the story is
  voice   {speaker, state}                          Audrey listening / thinking / speaking / waiting
  utterance {speaker, who: worker|audrey, text}     what was said, as on a headset
Real headset sessions emit the same `voice` and `utterance` events (see live.py).
"""

from __future__ import annotations

import asyncio
import os
from typing import Callable

from . import stories
from .gateway import Gateway

PACE = {"worker": 1.4, "audrey": 2.6, "note": 3.2, "approval": 2.2, "error": 0.5, "camera": 2.0, "think": 0.6, "pad": 0.5, "audio": 1.0}  # audio: how much of a recording's length to wait for


class Runner:
    def __init__(self, gateway: Callable[[], Gateway], reset: Callable[..., None]):
        self._gw, self._reset = gateway, reset
        self.story: dict | None = None
        self.status = "idle"        # idle | playing | paused | done
        self.step = 0
        self.mode = "recorded"    # recorded | agents
        self.error: str | None = None
        self.history: dict[str, str] = {}   # story id -> last outcome ("done"), kept across resets
        self._task: asyncio.Task | None = None
        self._ctx: dict = {}
        self._wake = asyncio.Event()

    @property
    def gw(self) -> Gateway:
        return self._gw()

    def snapshot(self) -> dict:
        return {"story": self.story["id"] if self.story else None, "status": self.status, "step": self.step, "mode": self.mode, "error": self.error,
                "total": len(self.story["steps"]) if self.story and self.mode == "recorded" else 0, "history": dict(self.history)}

    def _emit(self, **data) -> None:
        self.gw.emit("story", story=self.story["id"] if self.story else None, status=self.status,
                     step=self.step, total=len(self.story["steps"]) if self.story else 0, **data)

    # ----------------------------------------------------------------- controls
    async def control(self, action: str, story_id: str | None = None, mode: str | None = None) -> dict:
        mode = mode or self.mode
        if story_id and (not self.story or self.story["id"] != story_id or action == "restart" or mode != self.mode):
            self.mode = mode
            story = stories.find(story_id)
            if not story:
                raise KeyError(story_id)
            await self._load(story)
            if action == "restart":
                return self.snapshot()
        if not self.story:
            raise KeyError("no story loaded")
        if action == "play":
            if self.status == "done":
                await self._load(self.story)
            self.status = "playing"
            self._emit()
            self._ensure_task()
        elif action == "pause":
            if self.status == "playing":
                self.status = "paused"
                self._emit()
        elif action == "step":
            if self.status == "done":
                await self._load(self.story)
            if self.status != "playing" and self.step < len(self.story["steps"]):
                self.status = "paused"
                await self._run_step()
                self._after_step()
        elif action == "restart":
            await self._load(self.story)
        return self.snapshot()

    async def stop(self) -> None:
        if self._task and not self._task.done():
            self._task.cancel()
        self._task, self.story, self.status, self.step, self._ctx = None, None, "idle", 0, {}

    async def _load(self, story: dict) -> None:
        if self._task and not self._task.done():
            self._task.cancel()
            await asyncio.sleep(0)
        self._task = None
        self.clock = stories.StoryClock(story.get("start", "09:00"))
        self._reset(clock=self.clock)      # a fresh plant on story time: every scenario starts from the seed
        self.story, self.status, self.step, self._ctx, self.error = story, "paused", 0, {}, None
        self._emit()

    def _ensure_task(self) -> None:
        if not self._task or self._task.done():
            self._task = asyncio.create_task(self._loop())

    async def _loop(self) -> None:
        if self.mode == "agents":
            return await self._agents()
        while self.story and self.status == "playing" and self.step < len(self.story["steps"]):
            await self._run_step()
            self._after_step()

    async def _agents(self) -> None:
        """The job played by agents: they decide the lines; here we only count them and honour Pause."""
        from .agents import Crew

        async def gate() -> None:
            while self.status == "paused":
                await asyncio.sleep(0.3)
            self.step = crew.turns
            self._emit()

        story = self.story
        try:
            crew = Crew(lambda: self.gw, story, gate=gate, clock=self.clock)
            await crew.play()
            await crew.heard_until          # let the last line be heard
        except asyncio.CancelledError:
            raise
        except Exception as err:  # noqa: BLE001 - the page says why the agents stopped
            self.error = str(err)[:300]
        if self.story is story:
            self.step, self.status = crew.turns if "crew" in locals() else 0, "done"
            self.history[story["id"]] = "done"
            self._emit(error=self.error)

    def _after_step(self) -> None:
        if self.story and self.step >= len(self.story["steps"]):
            self.status = "done"
            self.history[self.story["id"]] = "done"
            self._emit()

    async def _run_step(self) -> None:
        step = self.story["steps"][self.step]
        self.clock.advance(step)
        phrases = stories.load().get("confirm_phrases", {})
        if "approve" in step:
            await self._await_erp_approval(step["approve"])
        for beat in stories.beats(self.gw, step, self._ctx, phrases):
            kind, wait = beat["kind"], PACE.get(beat["kind"], 1.0)
            if kind == "note":
                self._emit(note=beat["text"])
            elif kind == "worker":
                rec = stories.replay("worker", beat["who"], beat["text"])
                self.gw.emit("voice", speaker=beat["who"], state="listening")
                self.gw.emit("utterance", speaker=beat["who"], who="worker", text=beat["text"], mode="replay",
                             audio=f"/replay/{rec['audio']}" if rec else None)
                await asyncio.sleep(max(PACE["worker"], rec["seconds"] * PACE["audio"] + PACE["pad"]) if rec else PACE["worker"])
                self.gw.emit("voice", speaker=beat["who"], state="thinking")
                wait = PACE["think"]
            elif kind == "audrey":
                # what Audrey says aloud is the rule's message in the worker's language (as the live voice does)
                rec = stories.replay("audrey", beat["who"], beat["text"])
                self.gw.emit("voice", speaker=beat["who"], state="speaking")
                self.gw.emit("utterance", speaker=beat["who"], who="audrey", text=rec["spoken"] if rec else beat["text"],
                             english=beat["text"], mode="replay", interrupt=beat.get("interrupt", False),
                             notice=beat.get("notice", False), first=beat.get("first", False), audio=f"/replay/{rec['audio']}" if rec else None)
                wait = max(PACE["audrey"], rec["seconds"] * PACE["audio"] + PACE["pad"]) if rec else PACE["audrey"]
            await asyncio.sleep(wait)
            if kind == "audrey":
                self.gw.emit("voice", speaker=beat["who"], state="waiting")
        self.step += 1
        self._emit()

    async def _await_erp_approval(self, person: str) -> None:
        """When the request waits in ERPNext for this approver (an ``erp`` event with ``awaiting``), give them
        time to answer in ERPNext's desk before the story answers for them. AUDREY_ERP_APPROVAL_WAIT=0 skips it."""
        from .erp.link import ErpLink
        wait = float(os.environ.get("AUDREY_ERP_APPROVAL_WAIT", "90"))
        gw, story = self.gw, self.story
        link = next((ls.__self__ for ls in gw.listeners if isinstance(getattr(ls, "__self__", None), ErpLink)), None)
        pending = {e.id for e in gw.pending_approvals()}
        if wait <= 0 or not link or not link.user or not pending:
            return

        def open_doc():
            return next((d for ev in gw.events if ev["type"] == "erp" and ev.get("entry_id") in pending
                         for d in ev.get("docs", []) if d.get("awaiting") == person), None)

        loop = asyncio.get_running_loop()
        start = loop.time()
        while not open_doc() and loop.time() - start < 6:       # the draft is written off the event loop
            await asyncio.sleep(0.25)
        doc = open_doc()
        if not doc:
            return
        name = gw.plant.people.get(person, {}).get("name", person)
        self._emit(note=f"Waiting for {name} to approve {doc['name']} in ERPNext ({doc['url']}).")
        deadline = loop.time() + wait
        while self.story is story and pending & {e.id for e in gw.pending_approvals()} and loop.time() < deadline:
            await asyncio.sleep(0.5)
