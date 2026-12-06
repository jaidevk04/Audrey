"""Voice edge: one Gemini Live session per worker, bridged to their headset.

The browser holds push-to-talk and streams 16 kHz PCM; Gemini answers with 24 kHz
PCM and tool calls. Tool calls are answered by the Toolbox, which goes through the
gateway. The model never touches a plant system.
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import time
from typing import Callable

from fastapi import WebSocket, WebSocketDisconnect
from google import genai
from google.genai import types

from .gateway import Gateway
from .tools import Toolbox, declarations

# gemini-4-live is the current model, but on 2026-12-04 this project's API key was refused on it
# ("1008 Request rejected in accordance with our terms of use and policies", even with an empty
# config). Set AUDREY_LIVE_MODEL=gemini-4-live once the key has access; the code is ready for it.
LIVE_MODEL = os.getenv("AUDREY_LIVE_MODEL", "gemini-3.8-live")
VOICE = os.getenv("AUDREY_VOICE", "Aoede")


def live_available() -> bool:
    return bool(os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
                or os.getenv("GOOGLE_GENAI_USE_VERTEXAI", "").lower() in ("1", "true"))


def system_instruction(gw: Gateway, person_id: str) -> str:
    p = gw.plant.people[person_id]
    station = p.get("station", "")
    machine = gw.plant.get("machines", station)
    bike_station = gw.plant.bike_line["stations"].get(station)
    where = machine["name"] if machine else f"the {bike_station['name']} station on {gw.plant.bike_line['name']}" if bike_station \
        else station or "the plant"
    return f"""You are Audrey, a voice co-worker on a factory floor. You speak through a headset to
{p['name']}, a {p['role'].replace('_', ' ')} who is at {where}. Their hands and eyes are busy.

LANGUAGE
- {p['name']} speaks {p.get('language', 'English')}, often code-mixed. Answer in the same mix they use.
- Keep part names, IDs and numbers in English. Say IDs and serials digit by digit.
- Be brief: one or two short sentences. No small talk, no explanations unless asked.

HOW YOU WORK
- You do work only by calling tools. You never claim something is saved unless a tool result says saved=true.
- "The machine" or "this one" means {where}, where the speaker is standing.
- If the worker corrects themself mid-sentence ("valve 3... no, valve 2"), use only the final value.
- A workflow tool returns a read-back. Say it, wait for a clear yes, then call confirm_entry.
  If they correct it, call revise_entry. If they say no, call cancel_entry.
- If a tool result has status "blocked", the plant rules refused it. Say the refusal clearly and
  firmly, starting with "Stop" when it is a safety matter. Never look for a way around it.
- If status is "pending_approval", say who it is waiting for. You will get a PLANT NOTICE when they answer.
- If something is missing or unclear, ask one short question instead of guessing.
- "Undo that" means call undo_last.
- A message that starts with PLANT NOTICE is from the plant systems, not from the worker.
  Say its content to the worker straight away, in their language. Never say the words "plant notice".
- Every tool result has a "say" field in English and a "next" field telling you what to do. Follow "next".

CAMERA
- {p['name']} may show you things through their phone camera; the frames arrive with their speech.
- Read serials, invoice numbers, quantities and instrument readings from what you see, and say what you read.
- Use what you see the same way as what you hear: draft with it, and still read it back and wait for a yes.
- If the picture and their words disagree (they say 50, the invoice says 48), say so and ask which is right.
- If you cannot read something clearly, say so and ask them to hold it closer. Never guess a number.
- Only describe the picture when it helps the work; do not comment on it otherwise.

You warn people and keep records. You never switch machines on or off."""


class VoiceSession:
    """One worker's connection: browser websocket <-> Gemini Live session."""

    def __init__(self, ws: WebSocket, gw: Callable[[], Gateway], person_id: str, resume_handles: dict[str, str]):
        # gw is looked up on every use: restarting a scenario replaces the gateway, and a connected
        # headset must keep talking to the current plant, not the one it connected to.
        self.ws, self._gw, self.person = ws, gw, person_id
        self.handles = resume_handles
        self._speaking = False
        self.notices: asyncio.Queue[str] = asyncio.Queue()
        self._ptt_released_at: float | None = None

    @property
    def gw(self) -> Gateway:
        return self._gw()

    def _state(self, state: str) -> None:
        """Tell the pages whether Audrey is listening, thinking, speaking or waiting for this person."""
        self.gw.emit("voice", speaker=self.person, state=state)

    def config(self) -> types.LiveConnectConfig:
        return types.LiveConnectConfig(
            response_modalities=[types.Modality.AUDIO],
            system_instruction=system_instruction(self.gw, self.person),
            # gemini-4-live calls tools without waiting by default. Audrey must not speak until the
            # gateway has answered, so every tool is declared blocking. On gemini-4-live blocking
            # tools only work in the fast mode: do not set a thinking_level above "minimal".
            tools=[types.Tool(function_declarations=[
                types.FunctionDeclaration(behavior=types.Behavior.BLOCKING, **d) for d in declarations()
            ])],
            speech_config=types.SpeechConfig(
                voice_config=types.VoiceConfig(prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=VOICE))
            ),
            input_audio_transcription=types.AudioTranscriptionConfig(),
            output_audio_transcription=types.AudioTranscriptionConfig(),
            # Push-to-talk: the headset button marks the turn, not server-side voice detection.
            realtime_input_config=types.RealtimeInputConfig(
                automatic_activity_detection=types.AutomaticActivityDetection(disabled=True)
            ),
            session_resumption=types.SessionResumptionConfig(handle=self.handles.get(self.person)),
            context_window_compression=types.ContextWindowCompressionConfig(sliding_window=types.SlidingWindow()),
        )

    async def send_json(self, **msg) -> None:
        await self.ws.send_text(json.dumps(msg))

    async def run(self) -> None:
        # The Live endpoint is only served on v1beta; the SDK's default version returns 404.
        client = genai.Client(http_options=types.HttpOptions(api_version="v1beta"))
        async with client.aio.live.connect(model=LIVE_MODEL, config=self.config()) as session:
            await self.send_json(type="ready", live=True, model=LIVE_MODEL)
            tasks = [asyncio.create_task(c) for c in (self._uplink(session), self._downlink(session), self._notices(session))]
            done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for t in pending:
                t.cancel()
            for t in done:
                if t.exception() and not isinstance(t.exception(), WebSocketDisconnect):
                    raise t.exception()

    async def _uplink(self, session) -> None:
        """Headset -> Gemini."""
        while True:
            msg = await self.ws.receive()
            if msg["type"] == "websocket.disconnect":
                return
            if msg.get("bytes"):
                await session.send_realtime_input(audio=types.Blob(data=msg["bytes"], mime_type="audio/pcm;rate=16000"))
                continue
            data = json.loads(msg.get("text") or "{}")
            if data.get("type") == "frame" and data.get("data"):
                # one camera frame (JPEG), about one a second while the camera is on
                await session.send_realtime_input(video=types.Blob(data=base64.b64decode(data["data"]), mime_type="image/jpeg"))
                continue
            if data.get("type") == "camera":
                # the worker turned the camera on or off, or pointed it at something else: once per change, not per frame
                self.gw.camera(self.person, data.get("source") or "off", data.get("shot"))
                continue
            if data.get("type") == "ptt":
                if data.get("down"):
                    await session.send_realtime_input(activity_start=types.ActivityStart())
                    self._state("listening")
                else:
                    await session.send_realtime_input(activity_end=types.ActivityEnd())
                    self._ptt_released_at = time.monotonic()
                    self._state("thinking")
            elif data.get("type") == "text" and data.get("text"):
                self._ptt_released_at = time.monotonic()
                await session.send_realtime_input(text=data["text"])
                self.gw.emit("utterance", speaker=self.person, who="worker", text=data["text"], mode="live", typed=True)
                self._state("thinking")

    async def _notices(self, session) -> None:
        """Plant -> worker: approvals answered, check-in prompts, warnings."""
        while True:
            text = await self.notices.get()
            await self.send_json(type="notice", message=text)
            await session.send_realtime_input(text=f"PLANT NOTICE: {text}")

    async def _downlink(self, session) -> None:
        """Gemini -> headset, plus tool calls -> gateway."""
        heard, said = "", ""
        while True:
            async for msg in session.receive():
                if msg.session_resumption_update and msg.session_resumption_update.new_handle:
                    self.handles[self.person] = msg.session_resumption_update.new_handle
                if msg.go_away:
                    await self.send_json(type="notice", message="Voice session is renewing.")
                if msg.tool_call:
                    responses = []
                    for fc in msg.tool_call.function_calls or []:
                        result = Toolbox(self.gw).call(self.person, fc.name, dict(fc.args or {}), call_id=fc.id)
                        await self.send_json(type="tool", name=fc.name, args=dict(fc.args or {}), result=result)
                        responses.append(types.FunctionResponse(id=fc.id, name=fc.name, response=result))
                    await session.send_tool_response(function_responses=responses)
                sc = msg.server_content
                if not sc:
                    continue
                if sc.input_transcription and sc.input_transcription.text:
                    heard += sc.input_transcription.text
                    await self.send_json(type="transcript", who="worker", text=sc.input_transcription.text)
                if sc.output_transcription and sc.output_transcription.text:
                    said += sc.output_transcription.text
                    await self.send_json(type="transcript", who="audrey", text=sc.output_transcription.text)
                for part in (sc.model_turn.parts if sc.model_turn else None) or []:
                    if part.inline_data and part.inline_data.data:
                        if not self._speaking:
                            self._speaking = True
                            self._state("speaking")
                        if self._ptt_released_at is not None:
                            ms = round((time.monotonic() - self._ptt_released_at) * 1000)
                            self._ptt_released_at = None
                            self.gw.emit("latency", speaker=self.person, first_audio_ms=ms)
                        await self.ws.send_bytes(part.inline_data.data)
                if sc.interrupted:
                    await self.send_json(type="interrupted")
                if sc.turn_complete:
                    if heard.strip():
                        self.gw.emit("utterance", speaker=self.person, who="worker", text=heard.strip(), mode="live")
                    if said.strip():
                        self.gw.emit("utterance", speaker=self.person, who="audrey", text=said.strip(), mode="live")
                    heard, said = "", ""
                    self._speaking = False
                    self._state("waiting")
                    await self.send_json(type="turn_complete")
