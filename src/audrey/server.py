"""FastAPI app: voice websocket, approvals, the story runner, and the pages (overview and one per plant area)."""

from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]
load_dotenv(ROOT / ".env")

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect  # noqa: E402
from fastapi.responses import FileResponse, RedirectResponse  # noqa: E402
from fastapi.staticfiles import StaticFiles  # noqa: E402
from pydantic import BaseModel  # noqa: E402

from . import simulate, stories  # noqa: E402
from .erp import client as erp_client  # noqa: E402
from .erp.link import ErpLink  # noqa: E402
from .gateway import Gateway  # noqa: E402
from .live import LIVE_MODEL, VoiceSession, live_available  # noqa: E402
from .runner import Runner  # noqa: E402
from .tools import Toolbox, declarations  # noqa: E402

WEB = Path(__file__).parent / "web"


class Hub:
    """Holds the gateway and fans its events out to dashboards and headsets."""

    def __init__(self):
        self.dashboards: set[asyncio.Queue] = set()
        self.voices: dict[str, VoiceSession] = {}
        self.resume_handles: dict[str, str] = {}
        # counted across every scenario played since the server started (a restart replaces the gateway)
        self.session = self.new_session()
        # every ERPNext document written this session, with the job that wrote it (the full demo's recap reads it;
        # the gateway's own events start again with each job, ERPNext does not)
        self.erp_log: list[dict] = []
        # the real ERPNext, when .env has its key (scripts/erp_seed.py writes it); the loop is set at startup
        self.erp: ErpLink | None = ErpLink() if erp_client.enabled() else None
        self.reset()
        self.runner = Runner(lambda: self.gw, self.reset)
        self.checks = run_checks()

    @staticmethod
    def new_session() -> dict:
        return {"sentences": 0, "typed": 0, "records": 0, "approvals": 0, "unsafe_stopped": 0, "camera": 0, "erp_docs": 0, "since": None}

    def reset(self, clock=None) -> None:
        self.gw = Gateway(event_log=ROOT / "var" / "events.jsonl", **({"clock": clock} if clock else {}))
        self.gw.listeners.append(self.on_event)
        if self.erp:
            self.erp.attach(self.gw)
        self.toolbox = Toolbox(self.gw)
        self.resume_handles.clear()

    def on_event(self, event: dict) -> None:
        s, kind = self.session, event["type"]
        s["since"] = s["since"] or event["at"]
        if kind == "utterance" and event.get("who") == "worker":
            s["sentences"] += 1
            s["typed"] += 1 if event.get("typed") else 0
        elif kind == "written":
            s["records"] += len(event.get("records", []))
        elif kind == "decided" and event.get("approve"):
            s["approvals"] += 1
        elif kind == "rules" and not event.get("passed") and event.get("safety"):
            s["unsafe_stopped"] += 1
        elif kind == "camera" and event.get("source") != "off":
            s["camera"] += 1
        elif kind == "erp" and event.get("ok") and event.get("docs") and event.get("status") != "undone":
            runner = getattr(self, "runner", None)
            s["erp_docs"] += len(event["docs"])
            self.erp_log.append({"story": runner.story["id"] if runner and runner.story else None, "at": event["at"],
                                 "status": event.get("status"), "docs": event["docs"]})
        for q in self.dashboards:
            q.put_nowait(event)
        if event["type"] == "notify":
            for person in event["to"]:
                if person in self.voices:
                    self.voices[person].notices.put_nowait(event["message"])

    def location(self, entry) -> str:
        return simulate.location(self.gw, entry)

    def state(self) -> dict:
        gw = self.gw
        return {
            "live": live_available(),
            "live_model": LIVE_MODEL,
            "policy_version": gw.policy.version,
            "people": gw.plant.people,
            "connected": sorted(self.voices),
            "entries": [{**e.model_dump(mode="json"), "location": self.location(e)} for e in gw.entries.values()],
            "events": gw.events[-2500:],   # a whole scenario (the night is ~400 events)
            "plant": gw.plant.summary(),
            "bike_line": gw.plant.bike_line,
            # fixed reference data the pages need to explain a decision (limits, invoices, fitted parts)
            "reference": {"spaces": gw.plant.spaces, "invoices": gw.plant.invoices, "installed_parts": gw.plant.installed_parts},
            # what was written to which system of record, newest last (the "before" copies stay server-side)
            "receipts": [{k: v for k, v in r.items() if k != "before"} for r in gw.plant.receipts[-120:]],
            "runner": self.runner.snapshot(),
            "session": dict(self.session),
            "erp_log": self.erp_log[-200:],
            "checks": self.checks,
            # how the unscripted agents did over repeated runs (scripts/reliability.py writes it)
            "reliability": reliability(),
            "tools": declarations(),
            # the real ERPNext: connected or not, its address, and the last thing it refused
            "erp": self.erp.status() if self.erp else {"connected": False, "error": "ERP link off (ERP_SYNC=0, or no ERP_API_KEY in .env)"},
        }


def reliability() -> dict | None:
    f = ROOT / "var" / "reliability.json"
    try:
        return json.loads(f.read_text()) if f.exists() else None
    except ValueError:
        return None


def run_checks() -> list[dict]:
    """Play every evaluation check through the real rules on a throwaway plant, as the tests do."""
    out = []
    for s in stories.load()["stories"]:
        if s["group"] != "check":
            continue
        log = stories.play(Gateway(), s)
        out.append({"id": s["id"], "title": s["title"], "passed": all(r["ok"] for r in log)})
    return out


hub = Hub()


@asynccontextmanager
async def lifespan(app: FastAPI):
    async def watcher():
        while True:
            await asyncio.sleep(5)
            hub.gw.watch()

    tasks = [asyncio.create_task(watcher())]
    if hub.erp:
        hub.erp.loop = asyncio.get_running_loop()
        tasks.append(asyncio.create_task(hub.erp.run_poller()))
    yield
    for task in tasks:
        task.cancel()


app = FastAPI(title="Audrey", lifespan=lifespan)


@app.middleware("http")
async def fresh_pages(request, call_next):
    """Pages are revalidated on every visit too, so an edited page is never shown from the browser's cache."""
    res = await call_next(request)
    res.headers.setdefault("Cache-Control", "no-cache")
    return res


class FreshStatic(StaticFiles):
    """The pages' own files: always revalidated, so an edited script is never mixed with a cached older one."""

    async def get_response(self, path, scope):
        res = await super().get_response(path, scope)
        res.headers["Cache-Control"] = "no-cache"
        return res


app.mount("/static", FreshStatic(directory=WEB), name="static")
(ROOT / "replay").mkdir(exist_ok=True)
app.mount("/replay", StaticFiles(directory=ROOT / "replay"), name="replay")


@app.get("/overview")
def overview_page():
    return FileResponse(WEB / "overview.html")


@app.get("/twin")
def twin_home():
    return RedirectResponse("/twin/line-1")


@app.get("/twin/{area}")
def twin_page(area: str):
    """One plant area as a live 3D twin, with its approvals, a line to Audrey, its timeline and the people there."""
    return FileResponse(WEB / "twin.html")


@app.get("/api/sim/{story_id}")
def simulation(story_id: str):
    try:
        return simulate.record(story_id)
    except KeyError:
        raise HTTPException(404, "No such scenario")


@app.get("/")
def home():
    return RedirectResponse("/overview")


@app.get("/api/camera")
def camera_shots(area: str | None = None):
    """The simulated camera's pictures for an area page's Talk panel (camera.py; drawn by scripts/make_camera_shots.py)."""
    from . import camera
    return {"shots": camera.shots(area)}


@app.get("/api/stories")
def story_list():
    """The scenarios (config/stories.yaml), read fresh so edits show without a restart."""
    return stories.load()


class RunnerControl(BaseModel):
    action: str          # play | pause | step | restart
    story: str | None = None
    mode: str | None = None   # agents | recorded


@app.post("/api/runner")
async def runner_control(body: RunnerControl):
    if body.action not in ("play", "pause", "step", "restart"):
        raise HTTPException(400, "action must be play, pause, step or restart")
    try:
        if body.mode not in (None, "agents", "recorded"):
            raise HTTPException(400, "mode must be agents or recorded")
        if body.mode == "agents" and not live_available():
            raise HTTPException(400, "Agents need a Gemini key. Set GEMINI_API_KEY in Audrey/.env, or play the recorded version.")
        return await hub.runner.control(body.action, body.story, body.mode)
    except KeyError as err:
        raise HTTPException(404, f"No such scenario: {err}") from err


@app.get("/api/state")
def state():
    return hub.state()


class ToolCall(BaseModel):
    speaker: str
    name: str
    args: dict = {}


@app.post("/api/tool")
def call_tool(body: ToolCall):
    """Demo console: make the same tool call the voice agent would make."""
    if body.speaker not in hub.gw.plant.people:
        raise HTTPException(404, "Unknown badge")
    return hub.toolbox.call(body.speaker, body.name, body.args)


class Decision(BaseModel):
    approver: str
    approve: bool
    note: str = ""


@app.post("/api/approvals/{entry_id}")
def decide(entry_id: str, body: Decision):
    try:
        return hub.gw.decide(body.approver, entry_id, body.approve, body.note).model_dump(mode="json")
    except PermissionError as err:
        raise HTTPException(403, str(err)) from err
    except ValueError as err:
        raise HTTPException(404, str(err)) from err


@app.post("/api/demo/start")
async def demo_start():
    """The full demo starts: stop any job, and count this session from zero, so the recap is this run's alone."""
    await hub.runner.stop()
    hub.reset()
    hub.session, hub.erp_log = hub.new_session(), []
    return {"ok": True, "chapters": len((stories.load().get("demo") or {}).get("chapters", []))}


@app.post("/api/reset")
async def reset():
    await hub.runner.stop()
    hub.reset()
    return {"ok": True}


@app.websocket("/ws/events")
async def events(ws: WebSocket):
    await ws.accept()
    q: asyncio.Queue = asyncio.Queue()
    hub.dashboards.add(q)
    try:
        while True:
            await ws.send_text(json.dumps(await q.get(), default=str))
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        hub.dashboards.discard(q)


@app.websocket("/ws/voice")
async def voice(ws: WebSocket, badge: str):
    await ws.accept()
    if badge not in hub.gw.plant.people:
        await ws.close(code=4404, reason="Unknown badge")
        return
    if not live_available():
        await ws.send_text(json.dumps({"type": "ready", "live": False,
                                       "message": "No Gemini key configured. Set GEMINI_API_KEY in Audrey/.env."}))
        await ws.close()
        return
    session = VoiceSession(ws, lambda: hub.gw, badge, hub.resume_handles)
    hub.voices[badge] = session
    hub.gw.emit("session", speaker=badge, state="connected")
    try:
        await session.run()
    except WebSocketDisconnect:
        pass
    except Exception as err:  # noqa: BLE001 - tell the headset why voice stopped
        hub.gw.emit("session", speaker=badge, state="error", error=str(err)[:300])
        try:
            await ws.send_text(json.dumps({"type": "error", "message": str(err)[:300]}))
        except RuntimeError:
            pass
    finally:
        if hub.voices.get(badge) is session:
            del hub.voices[badge]
        hub.gw.emit("session", speaker=badge, state="disconnected")


def main() -> None:
    import uvicorn

    import os

    uvicorn.run("audrey.server:app", host="127.0.0.1", port=int(os.environ.get("AUDREY_PORT", "8040")), reload=False)


if __name__ == "__main__":
    main()
