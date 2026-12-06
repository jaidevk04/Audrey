"""Smoke test of the camera through the voice path, against a running server (needs a Gemini key).

    .venv/bin/python scripts/camera_smoke.py [host:port]

Suresh, at Effluent Tank 2, asks for an entry permit and shows the gas detector instead of reading it out.
The readings exist only in the picture, so the permit's oxygen and H2S values prove Audrey read them:

1. tank-gas-detector (O2 20.8 %, H2S 0 ppm): the draft carries those readings.
2. tank-gas-low-o2 (O2 18.9 %, H2S 2 ppm): the draft carries 18.9, and the plant's safety rule refuses entry.

Both also check the gateway recorded what the camera showed (the Timeline's "Seen" step).
Run it against a server with ERP_SYNC=0 unless you want entries written to ERPNext.
"""

import asyncio
import base64
import json
import sys
from pathlib import Path

import httpx
import websockets

BASE = sys.argv[1] if len(sys.argv) > 1 else "localhost:8040"
CAMERA = Path(__file__).resolve().parents[1] / "src/audrey/web/camera"
ASK = "Tank 2 ke andar jaana hai. Gas reading yeh dekho, meter dikha raha hoon. Entry permit chahiye."


async def turn(ws, timeout: float = 45) -> dict:
    out = {"audrey": "", "tools": []}
    async with asyncio.timeout(timeout):
        while True:
            msg = await ws.recv()
            if isinstance(msg, bytes):
                continue
            m = json.loads(msg)
            if m["type"] == "transcript" and m["who"] == "audrey":
                out["audrey"] += m["text"]
            elif m["type"] == "tool":
                out["tools"].append({"name": m["name"], "args": m["args"], "status": m["result"].get("status")})
            elif m["type"] == "turn_complete":
                return out


async def case(shot: str, o2: float, h2s: float, want: str) -> bool:
    httpx.post(f"http://{BASE}/api/reset").raise_for_status()
    frame = base64.b64encode((CAMERA / f"{shot}.jpg").read_bytes()).decode()
    async with websockets.connect(f"ws://{BASE}/ws/voice?badge=suresh", max_size=None) as ws:
        ready = json.loads(await ws.recv())
        if not ready.get("live"):
            print("voice is off on this server:", ready)
            return False
        await ws.send(json.dumps({"type": "camera", "source": "sim", "shot": shot}))
        for _ in range(2):
            await ws.send(json.dumps({"type": "frame", "data": frame}))
            await asyncio.sleep(1)
        await ws.send(json.dumps({"type": "text", "text": ASK}))
        t = await turn(ws)
    entry = [x for x in t["tools"] if x["name"] == "request_confined_entry"]
    events = httpx.get(f"http://{BASE}/api/state").json()["events"]
    seen = [e.get("seen") for e in events if e["type"] == "understood"]
    print(f"\n== {shot}: shows O2 {o2} %, H2S {h2s} ppm")
    print("   audrey:", t["audrey"].strip())
    print("   tools: ", [(x["name"], x["args"], x["status"]) for x in t["tools"]])
    print("   seen:  ", seen[-1]["what"] if seen and seen[-1] else None)
    a = entry[-1]["args"] if entry else {}
    ok = bool(entry) and abs(float(a.get("oxygen_pct", -1)) - o2) < .05 and abs(float(a.get("h2s_ppm", -1)) - h2s) < .05 \
        and entry[-1]["status"] == want and bool(seen and seen[-1])
    print("   PASS" if ok else f"   FAIL (wanted request_confined_entry with O2 {o2}, H2S {h2s} -> {want})")
    return ok


async def main() -> int:
    results = [await case("tank-gas-detector", 20.8, 0, "read_back"), await case("tank-gas-low-o2", 18.9, 2, "blocked")]
    print("\nPASS" if all(results) else "\nFAIL")
    return 0 if all(results) else 1


sys.exit(asyncio.run(main()))
