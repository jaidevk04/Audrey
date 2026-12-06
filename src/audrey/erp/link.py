"""The link between Audrey's gateway and a real ERPNext.

The rule stays the same: Gemini proposes, the plant's rules decide, and only then is
anything written. The gateway commits to its own plant model first; this module then
writes the matching ERPNext documents, and reports them as ``erp`` events. It never
lets the model write to ERPNext directly.

Each demo step is one module in ``audrey/erp/modules/`` that registers what it needs:

    from audrey.erp.link import on_entry, on_change, seed_step

    @on_entry("record_goods_receipt", "committed")
    def receipt(ctx):                       # runs after the gateway saved the entry
        doc = ctx.erp.create("Purchase Receipt", {...}, submit=True)
        return [ctx.ref(doc, "Delivery of 48 bearings, 2 rejected")]

    @on_change("Bin", fields=["item_code", "warehouse", "actual_qty"])
    def stock_moved(ctx, doc):              # someone else changed it in ERPNext
        ctx.gateway(lambda gw: gw.notify_person("raju", "..."))

    @seed_step(order=40)
    def seed(erp):                          # scripts/erp_seed.py runs these, in order
        ...

Statuses for ``on_entry``: committed, pending_approval, blocked, undone, rejected, cancelled.
An ``on_entry`` handler returns the documents it wrote (``ctx.ref(...)``); they go on an
``erp`` event, and an undo cancels them unless the module registers its own ``undone`` handler.
``on_change`` handlers see only changes made by someone other than Audrey's API user.
"""

from __future__ import annotations

import asyncio
import importlib
import pkgutil
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from .client import ErpClient, ErpError

ENTRY_HANDLERS: dict[tuple[str, str], list[Callable]] = {}
CHANGE_HANDLERS: list[dict] = []
SEED_STEPS: list[tuple[int, str, Callable]] = []


def on_entry(kind: str, status: str = "committed"):
    def wrap(fn):
        ENTRY_HANDLERS.setdefault((kind, status), []).append(fn)
        return fn
    return wrap


def on_change(doctype: str, fields: list[str] | None = None, filters: list | None = None, include_own: bool = False):
    def wrap(fn):
        CHANGE_HANDLERS.append({"doctype": doctype, "fields": sorted({"name", "modified", "modified_by", *(fields or [])}),
                                "filters": filters or [], "include_own": include_own, "fn": fn})
        return fn
    return wrap


def seed_step(order: int = 50):
    def wrap(fn):
        SEED_STEPS.append((order, f"{fn.__module__}.{fn.__name__}", fn))
        return fn
    return wrap


_loaded = False


def load_modules() -> None:
    """Import every module in audrey.erp.modules so its handlers register."""
    global _loaded
    if _loaded:
        return
    from . import modules
    for m in pkgutil.iter_modules(modules.__path__):
        importlib.import_module(f"{modules.__name__}.{m.name}")
    _loaded = True


@dataclass
class Ctx:
    """What a handler gets. ``gateway(fn)`` runs ``fn(gw)`` on the server's event loop and returns its result."""

    erp: Any
    link: "ErpLink"
    entry: Any = None
    status: str = ""
    docs: list[dict] = field(default_factory=list)   # documents earlier handlers wrote for this entry

    @property
    def gw(self):
        return self.link.gw

    @property
    def plant(self):
        return self.link.gw.plant

    def ref(self, doc: dict, what: str = "") -> dict:
        return self.erp.ref(doc, what)

    def gateway(self, fn: Callable[[Any], Any]) -> Any:
        return self.link.on_loop(lambda: fn(self.link.gw))


class ErpLink:
    """Attach to a gateway; write ERP documents after commits, and poll ERPNext for changes made by people."""

    def __init__(self, erp: Any | None = None, loop: asyncio.AbstractEventLoop | None = None):
        load_modules()
        self.erp = erp if erp is not None else ErpClient()
        self.loop = loop            # None: run inline (tests, scripts)
        self.gw = None
        self.user: str | None = None
        self.last_error: str | None = None
        self.docs: dict[str, list[dict]] = {}       # entry id -> documents written for it
        self._seen: set[tuple[str, str]] = set()
        self._marks: dict[str, str] = {}           # doctype -> last 'modified' seen
        self._lock = threading.Lock()

    # ------------------------------------------------------------ wiring
    def attach(self, gw) -> None:
        self.gw = gw
        gw.plant.erp_link = self   # lets a workflow's facts read live ERP data (breakdown: warranty end dates)
        self.docs.clear()
        self._seen.clear()
        gw.listeners.append(self._on_event)

    def status(self) -> dict:
        return {"connected": bool(self.user), "user": self.user, "url": getattr(self.erp, "url", ""),
                "error": self.last_error, "steps": sorted({k for k, _ in ENTRY_HANDLERS}),
                "watching": sorted({h["doctype"] for h in CHANGE_HANDLERS})}

    def connect(self) -> bool:
        self.user = self.erp.ping()
        self.last_error = None if self.user else f"ERPNext not reachable at {getattr(self.erp, 'url', '?')} or the API key is wrong"
        return bool(self.user)

    def on_loop(self, fn: Callable[[], Any]) -> Any:
        if self.loop is None or _on_thread(self.loop):
            return fn()
        fut: asyncio.Future = asyncio.run_coroutine_threadsafe(_call(fn), self.loop)
        return fut.result(timeout=30)

    def _emit(self, **data) -> None:
        gw = self.gw
        if self.loop is None or _on_thread(self.loop):
            gw.emit("erp", **data)
        else:
            self.loop.call_soon_threadsafe(lambda: gw.emit("erp", **data))

    # ------------------------------------------------------------ gateway -> ERPNext
    def _on_event(self, event: dict) -> None:
        if event["type"] != "entry" or not self.user:
            return
        entry = event["entry"]
        key = (entry["id"], entry["status"])
        if key in self._seen:
            return
        handlers = ENTRY_HANDLERS.get((entry["kind"], entry["status"]), [])
        if not handlers and not (entry["status"] == "undone" and self.docs.get(entry["id"])):
            return
        self._seen.add(key)
        e = self.gw.entries.get(entry["id"])
        job = lambda: self._run_entry(e, entry["status"], handlers)  # noqa: E731
        if self.loop is None:
            job()
        else:
            self.loop.run_in_executor(None, job)

    def _run_entry(self, e, status: str, handlers: list[Callable]) -> None:
        with self._lock:   # one entry at a time, in commit order
            ctx = Ctx(self.erp, self, e, status, list(self.docs.get(e.id, [])))
            if status == "undone" and not handlers:
                handlers = [_cancel_written]
            written: list[dict] = []
            for fn in handlers:
                started = time.monotonic()
                try:
                    refs = fn(ctx) or []
                    written += refs
                    ctx.docs += refs
                    self._emit(entry_id=e.id, speaker=e.speaker, kind=e.kind, status=status, ok=True, step=fn.__name__,
                               docs=refs, ms=round((time.monotonic() - started) * 1000))
                except (ErpError, Exception) as err:  # noqa: BLE001 - shown on the page, never breaks the gateway
                    msg = err.message if isinstance(err, ErpError) else f"{type(err).__name__}: {err}"
                    self.last_error = msg
                    self._emit(entry_id=e.id, speaker=e.speaker, kind=e.kind, status=status, ok=False, step=fn.__name__,
                               docs=[], error=msg[:300], ms=round((time.monotonic() - started) * 1000))
            if status != "undone":
                self.docs.setdefault(e.id, []).extend(written)

    # ------------------------------------------------------------ ERPNext -> gateway
    def poll_once(self) -> int:
        """Look for documents people changed in ERPNext since the last look; run their handlers. Returns how many."""
        if not self.user:
            return 0
        n = 0
        for doctype in {h["doctype"] for h in CHANGE_HANDLERS}:
            hs = [h for h in CHANGE_HANDLERS if h["doctype"] == doctype]
            fields = sorted({f for h in hs for f in h["fields"]})
            mark = self._marks.get(doctype)
            if mark is None:   # first look: start from now, do not replay history
                last = self.erp.list(doctype, fields=["modified"], order_by="modified desc", limit=1)
                self._marks[doctype] = last[0]["modified"] if last else "1900-01-01"
                continue
            rows = self.erp.list(doctype, [["modified", ">", mark]], fields, order_by="modified asc", limit=50)
            for row in rows:
                self._marks[doctype] = max(self._marks[doctype], row["modified"])
                for h in hs:
                    if row.get("modified_by") == self.user and not h["include_own"]:
                        continue
                    if h["filters"] and not _match(row, h["filters"]):
                        continue
                    n += 1
                    try:
                        h["fn"](Ctx(self.erp, self), row)
                    except Exception as err:  # noqa: BLE001
                        self.last_error = f"{h['fn'].__name__}: {err}"
                        self._emit(status="change", ok=False, step=h["fn"].__name__, doctype=doctype, name=row["name"],
                                   docs=[], error=str(err)[:300])
        return n

    async def run_poller(self, every: float = 2.0) -> None:
        while True:
            try:
                if not self.user:
                    await asyncio.to_thread(self.connect)
                if self.user:
                    await asyncio.to_thread(self.poll_once)
            except Exception as err:  # noqa: BLE001 - ERPNext restarting: try again
                self.last_error = str(err)[:300]
                self.user = None
            await asyncio.sleep(every if self.user else 10)


def _cancel_written(ctx: Ctx) -> list[dict]:
    """Default undo: cancel what was submitted for this entry, delete what is still a draft."""
    out = []
    for d in reversed(ctx.docs):
        if d.get("docstatus") == 1:
            ctx.erp.cancel(d["doctype"], d["name"])
        else:
            ctx.erp.delete(d["doctype"], d["name"])
        out.append({**d, "what": f"Reversed: {d.get('what') or d['name']}", "docstatus": 2})
    return out


def _match(row: dict, filters: list) -> bool:
    for f, op, val in filters:
        v = row.get(f)
        if op == "=" and v != val or op == "!=" and v == val or op == "in" and v not in val:
            return False
    return True


async def _call(fn):
    return fn()


def _on_thread(loop) -> bool:
    try:
        return asyncio.get_running_loop() is loop
    except RuntimeError:
        return False
