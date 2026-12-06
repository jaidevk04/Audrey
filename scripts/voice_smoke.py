"""Smoke test of the voice path against a running server, using typed turns.

    .venv/bin/python scripts/voice_smoke.py

Plays the dock-shortage scenario as Imran: speak, hear the read-back, say yes,
the stores supervisor approves, Audrey tells Imran. Needs a Gemini key in .env.
"""

import asyncio
import json
import sys

import httpx
import websockets

BASE = sys.argv[1] if len(sys.argv) > 1 else "localhost:8040"


async def turn(ws, label: str, timeout: float = 40) -> dict:
    """Collect one model turn: transcript, tool calls, audio bytes."""
    out = {"audrey": "", "tools": [], "audio_bytes": 0, "notices": []}
    try:
        async with asyncio.timeout(timeout):
            while True:
                msg = await ws.recv()
                if isinstance(msg, bytes):
                    out["audio_bytes"] += len(msg)
                    continue
                m = json.loads(msg)
                if m["type"] == "transcript" and m["who"] == "audrey":
                    out["audrey"] += m["text"]
                elif m["type"] == "tool":
                    out["tools"].append(f"{m['name']}({m['args']}) -> {m['result']['status']}")
                elif m["type"] == "notice":
                    out["notices"].append(m["message"])
                elif m["type"] == "error":
                    out["error"] = m["message"]
                    break
                elif m["type"] == "turn_complete":
                    break
    except TimeoutError:
        out["timeout"] = True
    print(f"\n== {label}")
    for k, v in out.items():
        if v:
            print(f"   {k}: {v}")
    return out


async def main() -> None:
    async with httpx.AsyncClient(base_url=f"http://{BASE}") as http:
        await http.post("/api/reset")
        async with websockets.connect(f"ws://{BASE}/ws/voice?badge=imran") as ws:
            print("ready:", json.loads(await ws.recv()))

            await ws.send(json.dumps({"type": "text", "text": "Invoice 7719. Bearing 6205, 48 box aaye, do damaged hain."}))
            await turn(ws, "Imran reports the delivery")

            await ws.send(json.dumps({"type": "text", "text": "Haan, sahi hai."}))
            await turn(ws, "Imran confirms")

            state = (await http.get("/api/state")).json()
            waiting = [e for e in state["entries"] if e["status"] == "pending_approval"]
            if not waiting:
                print("\nNothing reached approval; entries:", [(e["kind"], e["status"]) for e in state["entries"]])
                return
            r = await http.post(f"/api/approvals/{waiting[0]['id']}", json={"approver": "lakshmi", "approve": True})
            print("\napproval:", r.json()["status"])
            await turn(ws, "Audrey tells Imran the approval came through")

            state = (await http.get("/api/state")).json()
            print("\ngoods receipts:", state["plant"]["goods_receipts"])
            print("latency events:", [e["first_audio_ms"] for e in state["events"] if e["type"] == "latency"])


asyncio.run(main())
