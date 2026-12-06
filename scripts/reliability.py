"""How often do the unscripted agents get it right? Plays every area scenario with the three agents, several times,
and checks each run against what the recorded version of the same job proves:

    caught    every kind of request the plant rules refuse in the recorded job was also refused in the agents' run
              (the slip happened and Audrey, through the rules, stopped it)
    finished  every kind of request that ends up saved in the recorded job was also saved in the agents' run

    .venv/bin/python scripts/reliability.py            # 3 runs of each scenario (needs GEMINI_API_KEY)
    .venv/bin/python scripts/reliability.py 5 tank     # 5 runs, only scenarios whose id or area contains "tank"

Writes var/reliability.json, which the Overview shows. No voices are made; this measures decisions, not speech.
"""

from __future__ import annotations

import asyncio
import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(ROOT / ".env")

from audrey import stories  # noqa: E402
from audrey.agents import Crew, GeminiBrain  # noqa: E402
from audrey.gateway import Gateway  # noqa: E402
from audrey.plant import Plant  # noqa: E402


def fresh(story: dict) -> tuple[Gateway, stories.StoryClock]:
    clock = stories.StoryClock(story.get("start", "09:00"))
    return Gateway(plant=Plant(now=datetime(2026, 12, 5, 2, 10)), clock=clock), clock


def outcome(gw: Gateway) -> tuple[set, set]:
    es = list(gw.entries.values())
    return {e.kind for e in es if e.status == "blocked"}, {e.kind for e in es if e.status == "committed"}


async def one(story: dict, want: tuple[set, set], gate: asyncio.Semaphore) -> dict:
    async with gate:
        gw, clock = fresh(story)
        try:
            await Crew(lambda: gw, story, brain=GeminiBrain(), pace=0, clock=clock).play()
        except Exception as err:  # noqa: BLE001
            return {"caught": False, "finished": False, "error": str(err)[:200]}
        blocked, saved = outcome(gw)
        return {"caught": want[0] <= blocked, "finished": want[1] <= saved,
                "missed": sorted(want[0] - blocked), "unsaved": sorted(want[1] - saved)}


async def main() -> None:
    runs = int(sys.argv[1]) if len(sys.argv) > 1 else 3
    only = sys.argv[2] if len(sys.argv) > 2 else ""
    doc = stories.load()
    # the area jobs; the full demo's chapters are copies of them with camera steps, which agents cannot use
    todo = [s for s in doc["stories"] if s.get("area") and s.get("group") != "demo" and (only in s["id"] or only in s["area"])]
    wants = {}
    for s in todo:
        gw, _ = fresh(s)
        stories.play(gw, s, doc.get("confirm_phrases", {}))
        wants[s["id"]] = outcome(gw)
    gate = asyncio.Semaphore(6)
    results = await asyncio.gather(*[one(s, wants[s["id"]], gate) for s in todo for _ in range(runs)])
    out = {"at": datetime.now().isoformat(timespec="minutes"), "runs_each": runs, "scenarios": []}
    for i, s in enumerate(todo):
        rs = results[i * runs:(i + 1) * runs]
        row = {"id": s["id"], "title": s["title"], "area": s["area"], "runs": runs, "has_slip": bool(wants[s["id"]][0]),
               "caught": sum(r["caught"] for r in rs), "finished": sum(r["finished"] for r in rs),
               "notes": sorted({n for r in rs for n in ([r["error"]] if r.get("error") else [f"not refused: {k}" for k in r["missed"]] + [f"not saved: {k}" for k in r["unsaved"]])})}
        out["scenarios"].append(row)
        print(f"{s['id']:22} caught {row['caught']}/{runs}  finished {row['finished']}/{runs}  {'; '.join(row['notes'])[:110]}")
    out["caught"] = sum(r["caught"] for r in out["scenarios"] if r["has_slip"])
    out["finished"] = sum(r["finished"] for r in out["scenarios"])
    out["total"] = runs * len(todo)
    out["total_with_slip"] = runs * sum(1 for r in out["scenarios"] if r["has_slip"])
    f = ROOT / "var" / "reliability.json"
    f.parent.mkdir(exist_ok=True)
    f.write_text(json.dumps(out, indent=1))
    print(f"\ncaught {out['caught']}/{out['total_with_slip']} · finished {out['finished']}/{out['total']} -> {f}")


asyncio.run(main())
