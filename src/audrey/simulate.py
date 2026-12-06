"""Records one scenario from start to end so a page can play, pause and scrub it.

The story runs once, here, through the same beats, tools and plant rules as the live runner
(stories.beats), on a fresh plant and story clock. Nothing is invented on the way: every line is what
was said (with its replay audio), every activity step comes from a gateway event, and every
snapshot is the plant as the gateway held it at that moment.

    {id, title, ..., duration,
     lines:     [{t, dur, who: worker|audrey|approver, speaker, text, english?, audio?}]
     notes:     [{t, dur, text}]
     steps:     [{t, kind, status, text, entry?, quote?, told?, records?, resolve?: {t, status, note}}]
     snapshots: [{t, plant, entries, latest}]}

Step kinds and their status (a step may change status later; `resolve` says when and to what):
    Decision made        approved (allowed) | rejected (a rule refused it) | pending (needs approval / a yes)
    Dictated back        pending -> approved (the worker said yes) | revised (they corrected it)
    Revised              revised
    Approval sent        pending -> approved | rejected
    Approval received    approved      Approval rejected   rejected
    Written              approved
"""

from __future__ import annotations

from functools import lru_cache

from . import stories
from .gateway import Gateway
from .runner import PACE


def location(gw: Gateway, entry) -> str:
    """Where on the floor an entry is about: a machine, a confined space or the speaker's station."""
    plant = gw.plant
    if entry.fields.get("to_machine"):
        return plant.resolve_machine(entry.fields["to_machine"]) or ""
    if entry.fields.get("machine"):
        return plant.resolve_machine(entry.fields["machine"]) or ""
    if entry.fields.get("station"):
        return plant.resolve_station(entry.fields["station"]) or plant.resolve_bike_station(entry.fields["station"]) or ""
    if entry.kind.startswith(("request_confined", "confined_")):
        return "TANK-2"
    return plant.people[entry.speaker].get("station", "")


def _snapshot(gw: Gateway, t: float) -> dict:
    entries = [{**e.model_dump(mode="json", exclude={"receipts"}), "location": location(gw, e)} for e in gw.entries.values()]
    last = next((ev["entry"]["id"] for ev in reversed(gw.events) if ev["type"] == "entry"), None)
    return {"t": round(t, 2), "plant": gw.plant.summary(), "entries": entries, "latest": last}


def _cap(s: str) -> str:
    return s[:1].upper() + s[1:] if s else s


@lru_cache(maxsize=32)
def record(story_id: str) -> dict:
    story = stories.find(story_id)
    if not story:
        raise KeyError(story_id)
    doc = stories.load()
    phrases = doc.get("confirm_phrases", {})
    clock = stories.StoryClock(story.get("start", "09:00"))
    gw = Gateway(clock=clock)
    people = gw.plant.people
    name = lambda p: people.get(p, {}).get("name", p)
    role = lambda r: (r or "").replace("_", " ")

    lines, notes, steps, snaps = [], [], [], []
    by_entry: dict[str, dict] = {}        # entry id -> its open steps, to resolve later
    understood: dict[str, dict] = {}
    now = {"t": 0.0}

    def step(kind: str, status: str, text: str, entry: str | None = None, **extra) -> dict:
        s = {"t": round(now["t"], 2), "kind": kind, "status": status, "text": text, **({"entry": entry} if entry else {}), **extra}
        steps.append(s)
        if entry:
            by_entry.setdefault(entry, {})[kind] = s
        return s

    def resolve(entry: str, kind: str, status: str, note: str) -> None:
        s = by_entry.get(entry, {}).get(kind)
        if s and s["status"] == "pending" and "resolve" not in s:
            s["resolve"] = {"t": round(now["t"], 2), "status": status, "note": note}

    def on_event(ev: dict) -> None:
        kind, eid = ev["type"], ev.get("entry_id")
        if kind == "understood":
            understood[eid] = ev
        elif kind == "rules" and eid:
            u = understood.get(eid, {})
            what = _cap(u.get("action", "request"))
            fields = ", ".join(f"{k} {v}" for k, v in u.get("fields", [])[:3])
            what = f"{what} ({fields})" if fields else what
            if not ev["passed"]:
                prev = by_entry.get(eid, {}).get("Decision made")
                if prev and prev["status"] == "pending":   # refused at the yes or after approval: the plant changed
                    resolve(eid, "Decision made", "rejected", "Refused when checked again")
                step("Decision made", "rejected", f"{what}: refused. {ev['reason']}", eid, safety=ev.get("safety", False))
            elif ev.get("needs_approval"):
                step("Decision made", "pending", f"{what}: allowed, but {ev['reason'].rstrip('.')}.", eid)
            else:
                step("Decision made", "approved", f"{what}: allowed. {ev['reason']}", eid)
        elif kind == "entry":   # a tier-3 action needs a person's approval even when no rule asked for it
            e, dec = ev["entry"], by_entry.get(ev["entry"]["id"], {}).get("Decision made")
            if dec and e.get("approver_role") and e["status"] == "read_back" and dec["status"] == "approved" and "resolve" not in dec:
                dec["status"] = "pending"
                dec["text"] = dec["text"].replace(": allowed.", f": allowed by the rules; it needs the {role(e['approver_role'])}'s approval.", 1)
        elif kind == "confirmed":
            resolve(eid, "Dictated back", "approved", f"{name(ev['speaker'])} said yes")
        elif kind == "decided":
            ok = ev["approve"]
            resolve(eid, "Approval sent", "approved" if ok else "rejected", f"{name(ev['approver'])} answered")
            resolve(eid, "Decision made", "approved" if ok else "rejected", f"{'Approved' if ok else 'Rejected'} by {name(ev['approver'])}")
            step("Approval received" if ok else "Approval rejected", "approved" if ok else "rejected",
                 f"{name(ev['approver'])} {'approved' if ok else 'said no'} on the phone"
                 + (f" after {round(ev['waited_seconds'] / 60)} min." if ev.get("waited_seconds") else "."), eid)
        elif kind == "written":
            step("Written", "approved", "; ".join(f"{r['what']} ({r['system']})" for r in ev["records"]) + ".", eid, records=ev["records"])
        elif kind == "notify":
            told = [f"{name(p)} ({role(people.get(p, {}).get('role'))})" for p in ev["to"]]
            e = gw.entries.get(eid) if eid else None
            if e and e.status == "pending_approval" and ev.get("role") == e.approver_role and "Approval sent" not in by_entry.get(eid, {}):
                step("Approval sent", "pending", f"To {', '.join(told)}: {ev['message']}", eid, to=told)
            else:   # the people told: shown on the latest step of that entry (or the latest step at all)
                target = (list(by_entry.get(eid, {}).values()) or steps[-1:] or [None])[-1]
                if target is not None:
                    target.setdefault("told", []).extend(x for x in told if x not in target.get("told", []))

    def snap(at: float) -> None:   # keep a snapshot only when something in it changed
        s = _snapshot(gw, at)
        if not snaps or {k: v for k, v in s.items() if k != "t"} != {k: v for k, v in snaps[-1].items() if k != "t"}:
            snaps.append(s)

    gw.listeners.append(on_event)
    ctx: dict = {}
    snap(0)
    for st in story["steps"]:
        clock.advance(st)
        it, prev = stories.beats(gw, st, ctx, phrases), None
        while True:
            base = now["t"]
            now["t"] = base + 0.3              # what the tools do happens just after the words that asked for it
            try:
                beat = next(it)
            except StopIteration:
                now["t"] = base
                break
            snap(base + 0.3)                    # the plant as the rules just left it
            kind = beat["kind"]
            # then Audrey answers a moment later (the checks are already on screen by then)
            now["t"] = base + (PACE["think"] if prev == "worker" and kind == "audrey" else 0)
            prev = kind
            if kind == "note":
                dur = PACE["note"] + len(beat["text"]) / 60
                notes.append({"t": round(now["t"], 2), "dur": round(dur, 2), "text": beat["text"]})
            elif kind == "worker":
                rec = stories.replay("worker", beat["who"], beat["text"])
                dur = max(PACE["worker"], rec["seconds"] + PACE["pad"]) if rec else PACE["worker"] + len(beat["text"]) / 25
                lines.append({"t": round(now["t"], 2), "dur": round(dur, 2), "who": "worker", "speaker": beat["who"], "text": beat["text"],
                              **({"audio": f"/replay/{rec['audio']}"} if rec else {})})
                if st.get("correction") and beat["text"] == st.get("text"):   # a fix the worker made in the same breath
                    now["t"] += dur * 0.5
                    step("Revised", "revised", f"{name(beat['who'])} corrected it mid-sentence: {st['correction']}. Audrey used the corrected value.")
                    now["t"] -= dur * 0.5
            elif kind == "audrey":
                rec = stories.replay("audrey", beat["who"], beat["text"])
                spoken = rec["spoken"] if rec else beat["text"]
                dur = max(PACE["audrey"], rec["seconds"] + PACE["pad"]) if rec else PACE["audrey"] + len(spoken) / 25
                lines.append({"t": round(now["t"], 2), "dur": round(dur, 2), "who": "audrey", "speaker": beat["who"], "text": spoken,
                              "english": beat["text"], "interrupt": beat.get("interrupt", False), "notice": beat.get("notice", False),
                              **({"audio": f"/replay/{rec['audio']}"} if rec else {})})
                if beat.get("status") == "read_back":
                    e = gw.entries.get(ctx["last"].get("entry_id", "")) if ctx.get("last") else None
                    if e:
                        step("Dictated back", "pending", f"Audrey read it back to {name(beat['who'])} before saving:", e.id, quote=beat["text"])
                        if e.supersedes:
                            resolve(e.supersedes, "Dictated back", "revised", "Corrected mid-sentence")
                            changed = ", ".join(f"{k.replace('_', ' ')} {v}" for k, v in (st.get("revise") or {}).items())
                            step("Revised", "revised", f"{name(beat['who'])} corrected the draft: {changed or 'details changed'}. The old draft is kept, marked superseded.", e.id)
            elif kind == "approval":
                dur = PACE["approval"]
                lines.append({"t": round(now["t"], 2), "dur": round(dur, 2), "who": "approver", "speaker": beat["who"],
                              "text": "Approved." if beat["status"] != "rejected" else "Rejected."})
            else:
                dur = PACE["error"]
            now["t"] += dur
            snap(now["t"])
    # steps fire in event order; keep them in time order for the panel
    steps.sort(key=lambda s: s["t"])
    return {
        "id": story["id"], "title": story["title"], "proves": story.get("proves") or story.get("summary", ""),
        "situation": story.get("situation", ""), "today": story.get("today", ""), "picture": story.get("picture"),
        "duration": round(now["t"] + 1.5, 2), "people": people, "reference": {"spaces": gw.plant.spaces, "invoices": gw.plant.invoices,
        "installed_parts": gw.plant.installed_parts}, "bike_line": gw.plant.bike_line,
        "cast": sorted({x for st in story["steps"] for x in (st.get("who"), st.get("approve")) if x}),
        "lines": lines, "notes": notes, "steps": steps, "snapshots": snaps,
    }
