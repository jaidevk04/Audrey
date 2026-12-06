"""A job played by agents, not by a script.

Three kinds of agent work one job together, each a separate Gemini conversation:
  worker    a person on the floor (Priya, Kumar...). Gets a brief of the job and the slip they will make,
            and decides for themself what to say next from what Audrey tells them.
  audrey    the voice co-worker. Hears the worker's line, chooses the tool call herself (the same
            tools and instructions as the live headset) and answers in the worker's language.
  approver  the supervisor asked to approve. Reads the request and decides yes or no.
The plant rules still decide everything: an agent can only ask, the gateway saves or refuses.
Nobody's lines, tool calls or outcomes are written down in advance; only the brief is (config/stories.yaml).

The runner drives this (`Crew.play`) and the pages follow it through the same events a headset emits:
`voice`, `utterance`, `tool_call`, `rules`, `entry`, `notify`, `decided`.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import json
import os
import re
import time
import wave
from datetime import timedelta
from pathlib import Path
from typing import Awaitable, Callable

from .gateway import Gateway
from .workflows import WORKFLOWS
from .live import system_instruction
from .tools import Toolbox, declarations

MODEL = os.getenv("AUDREY_AGENT_MODEL", "gemini-3.5-flash-lite")
TTS_MODEL = os.getenv("AUDREY_AGENT_TTS", "gemini-3.8-flash-lite-tts")
SPEAK = os.getenv("AUDREY_AGENT_VOICE", "1") != "0"     # set AUDREY_AGENT_VOICE=0 for bubbles only
VOICE_DIR = Path(__file__).resolve().parents[2] / "replay" / "live"     # served at /replay/live
# Indian speech: each line is voiced in the speaker's own locale (Hindi or Tamil mixed with English, Indian English otherwise)
LOCALE = {"Hindi-English": "hi-IN", "Tamil-English": "ta-IN", "English": "en-IN"}
AUDREY_VOICE = os.getenv("AUDREY_VOICE", "Aoede")
VOICES = {"priya": "Kore", "asha": "Leda", "geeta": "Kore", "deepa": "Leda", "sunita": "Kore", "meena": "Leda", "fatima": "Kore", "lakshmi": "Leda", "nisha": "Kore",
          "kumar": "Charon", "manoj": "Puck", "farhan": "Fenrir", "imran": "Puck", "suresh": "Fenrir", "raju": "Charon", "ravi": "Puck"}
MAX_ROUNDS = 26          # a round = every worker gets a turn; a full pump round is about 14
MAX_TOOL_HOPS = 6        # tool calls Audrey may chain while answering one line

WORKER = """You are {name}, a {role} in an Indian factory, at {where}. You wear a headset and talk to Audrey,
the plant's voice co-worker, while your hands are busy. You speak {language}, code-mixed, the way people
on a shop floor really talk: short and spoken.

YOUR JOB RIGHT NOW
{brief}

WHAT YOU GET WRONG (you do not see it as a mistake until Audrey tells you)
{slip}

HOW TO ANSWER
- Each turn, write only the one short line you say aloud next (about 12 words at most). No quotes,
  no stage directions, no translation.
- Report one thing at a time, in the order you would really do it.
- When Audrey reads something back and it is right, just say yes in your language. If it is wrong, correct it.
- When Audrey refuses or stops you, react as a real worker would: accept it, do what is needed, then report that.
- Use only the numbers and names in your job. Never invent readings, invoices or part names.
- If your job says to wait until Audrey tells you something, write exactly WAIT until she has told you.
- If you are waiting for someone else (an approval, a colleague) and have nothing to say, write exactly WAIT.
- WAIT and DONE are written alone, never after other words.
- When the job is completely finished and Audrey has confirmed the last thing, write exactly DONE."""

APPROVER = """You are {name}, the {role} of an Indian factory. A request has arrived on your phone and you
must decide it now, as a careful, experienced {role} would: approve what is safe and reasonable, reject what is not.

REQUEST
{message}

DETAILS
Asked by: {asker}. Kind of request: {kind}. Fields: {fields}. Warnings from the plant rules: {warnings}.
What this kind of request is: {about}
What the plant's systems show right now: {facts}
The plant's rules: {rules}

Decide on the facts above, as they stand now. The plant's rules have already refused anything unsafe they
cover; your job is the judgement they leave to a person.

Answer with JSON only: {{"approve": true or false, "note": "one short sentence saying why"}}"""


AUDREY_EXTRA = """

Never say the name of a tool or anything in code. If a worker asks what to do and you have nothing for them, say so in one short sentence.
When a safety rule has refused something, nobody can approve it away: never say or imply that an approval is awaited or could allow it.
Say what would make it safe (for example: ventilate and test the air again), and repeat the refusal as often as you are asked."""


class GeminiBrain:
    """One Gemini conversation per agent, kept on the server by its interaction id."""

    def __init__(self):
        from google import genai
        self.client = genai.Client(http_options={"api_version": "v1beta"})
        self.prev: dict[str, str] = {}

    async def turn(self, key: str, system: str, said, tools: list[dict] | None = None, as_json: bool = False) -> dict:
        kwargs = {"model": MODEL, "input": said, "system_instruction": system}
        if key in self.prev:
            kwargs["previous_interaction_id"] = self.prev[key]
        if tools:
            kwargs["tools"] = tools
        if as_json:
            kwargs["response_format"] = {"type": "text", "mime_type": "application/json"}
        it = await asyncio.to_thread(self.client.interactions.create, **kwargs)
        self.prev[key] = it.id
        calls = [{"id": s.id, "name": s.name, "args": dict(s.arguments or {})} for s in (it.steps or []) if getattr(s, "type", "") == "function_call"]
        return {"text": (it.output_text or "").strip(), "calls": calls}

    async def speak(self, text: str, voice: str, locale: str) -> bytes | None:
        """The line as speech (WAV), in the speaker's Indian locale."""
        it = await asyncio.to_thread(self.client.interactions.create, model=TTS_MODEL, input=text,
                                     generation_config={"speech_config": [{"voice": voice, "language": locale}]})
        au = it.output_audio
        if not au:
            return None
        return bytes(au.data) if isinstance(au.data, (bytes, bytearray)) else base64.b64decode(au.data)


def function_tools() -> list[dict]:
    return [{"type": "function", "name": d["name"], "description": d["description"], "parameters": d["parameters_json_schema"]} for d in declarations()]


def cast_of(story: dict) -> list[str]:
    """Everyone who speaks in the recorded version, then anyone else given a brief (Sunita at Station 3 only listens,
    until Audrey tells her something)."""
    seen: list[str] = []
    for st in story["steps"]:
        if st.get("who") and st["who"] not in seen:
            seen.append(st["who"])
    for who in story.get("briefs", {}):
        if who not in seen:
            seen.append(who)
    return seen


# Story steps that are not anyone speaking, which the agents cannot do: someone changes a record in ERPNext (`office`).
# The ones before the first spoken line are run as the recorded version runs them, then the agents take over.
# Not `camera`: Audrey's agent is a text conversation and sees no picture, so recording what it showed would be untrue.
OPENING_STEPS = ("office",)


class Crew:
    def __init__(self, gw: Callable[[], Gateway], story: dict, brain=None,
                 gate: Callable[[], Awaitable[None]] | None = None, pace: float = 1.0, clock=None):
        self._gw, self.story, self.brain = gw, story, brain or GeminiBrain()
        self.gate, self.pace, self.clock = gate, pace, clock
        self.cast = cast_of(story)
        self.tools = function_tools()
        self.turns = 0
        self.heard_until: asyncio.Future = None  # type: ignore[assignment]

    @property
    def gw(self) -> Gateway:
        return self._gw()

    # ------------------------------------------------------------------ the three agents
    def _where(self, who: str) -> str:
        p, plant = self.gw.plant.people[who], self.gw.plant
        st = p.get("station", "")
        machine, bike = plant.get("machines", st), plant.bike_line["stations"].get(st)
        return machine["name"] if machine else f"the {bike['name']} station on Line 1" if bike else st or "the plant"

    async def worker_says(self, who: str, heard: str) -> str:
        p, brief = self.gw.plant.people[who], self.story.get("briefs", {}).get(who) or self.story.get("brief", self.story.get("summary", ""))
        system = WORKER.format(name=p["name"], role=p["role"].replace("_", " "), where=self._where(who), language=p.get("language", "English"),
                               brief=brief, slip=self.story.get("slips", {}).get(who) or self.story.get("slip", "Nothing in particular."))
        out = await self.brain.turn(f"worker:{who}", system, heard)
        return out["text"].strip().strip('"').splitlines()[0].strip() if out["text"] else "WAIT"

    async def audrey_answers(self, who: str, said: str, first: bool = False) -> str:
        """Audrey hears one line (or a plant notice), calls whatever tools she chooses, and answers."""
        tb, key, inp, english = Toolbox(self.gw), f"audrey:{who}", said, ""
        for hop in range(MAX_TOOL_HOPS):
            out = await self.brain.turn(key, system_instruction(self.gw, who) + AUDREY_EXTRA, inp, tools=self.tools)
            if not out["calls"]:
                if hop == 0:       # she answered from what she already knew: nothing looked up, nothing changed
                    self.gw.emit("agent", agent="audrey", speaker=who, did="answered without a tool call",
                                 why="Nothing new to act on: no look-up was needed and nothing was changed." if not said.startswith("PLANT NOTICE") else "Passed on what the plant reported.")
                break
            results = []
            for c in out["calls"]:
                r = tb.call(who, c["name"], c["args"], call_id=None)
                english = r.get("say", english)
                results.append({"type": "function_result", "call_id": c["id"], "name": c["name"], "result": json.dumps(r, default=str)})
            inp = results
        text = out["text"] or english
        if not text:
            return ""
        last = next((e for e in reversed(list(self.gw.entries.values())) if e.speaker == who), None)
        await self.heard_until                      # let the worker finish speaking before Audrey answers
        self.gw.emit("voice", speaker=who, state="speaking")
        await self.say(who, "audrey", text, english=english or None, first=first,
                       interrupt=bool(last and last.safety_stop and last.status == "blocked"), notice=said.startswith("PLANT NOTICE"))
        return text

    async def say(self, speaker: str, who: str, text: str, **extra) -> None:
        """Emit a spoken line at once (the bubble), then its voice as a `speech` event when it is ready.
        `heard_until` resolves when the line has been heard, so the next speaker waits for it and nobody talks over anybody;
        meanwhile the next agent is already thinking, which is what keeps the conversation moving."""
        ev = self.gw.emit("utterance", speaker=speaker, who=who, text=text, mode="agents", **extra)
        speak = getattr(self.brain, "speak", None)

        async def voiced() -> None:
            seconds = self._read(text)
            if SPEAK and speak and self.pace:
                try:
                    wav = await speak(text, AUDREY_VOICE if who == "audrey" else VOICES.get(speaker, "Puck"),
                                      LOCALE.get(self.gw.plant.people[speaker].get("language", "English"), "en-IN"))
                    if wav:
                        with wave.open(io.BytesIO(wav)) as w:
                            seconds = w.getnframes() / w.getframerate() + 0.3
                        name = hashlib.sha1(f"{time.time()}|{text}".encode()).hexdigest()[:16] + ".wav"
                        VOICE_DIR.mkdir(parents=True, exist_ok=True)
                        (VOICE_DIR / name).write_bytes(wav)
                        self.gw.emit("speech", speaker=speaker, who=who, of=(ev or {}).get("seq"), audio=f"/replay/live/{name}", seconds=round(seconds, 1))
                except Exception:  # noqa: BLE001 - a line without a voice is still shown
                    pass
            await asyncio.sleep(seconds)

        self.heard_until = asyncio.ensure_future(voiced())

    async def approver_decides(self, entry) -> None:
        people = self.gw.plant.people
        approver = next((pid for pid, p in people.items() if p["role"] == entry.approver_role and pid != entry.speaker), None)
        if not approver:
            return
        asks = [e for e in self.gw.events if e["type"] == "notify" and e.get("entry_id") == entry.id]
        # what an approver's phone shows besides the request: what was looked up for it and what the rules found
        looked = [f"{i['system']}: {i['found']}" for e in self.gw.events if e["type"] == "lookup" and e.get("entry_id") == entry.id for i in e["items"]]
        rules = next((e for e in reversed(self.gw.events) if e["type"] == "rules" and e.get("entry_id") == entry.id), None)
        rules_words = "none recorded" if not rules else (f"{rules.get('checked', 0)} checked; passed" + (f"; needs a person because: {rules['reason']}" if rules.get("needs_approval") else "")
                                                         if rules.get("passed") else f"refused: {rules.get('reason')}")
        wf = WORKFLOWS.get(entry.kind)
        system = APPROVER.format(name=people[approver]["name"], role=entry.approver_role.replace("_", " "), message=asks[-1]["message"] if asks else entry.say,
                                 asker=people[entry.speaker]["name"], kind=entry.kind.replace("_", " "), fields=json.dumps(entry.fields), warnings="; ".join(entry.warnings) or "none",
                                 about=wf.description if wf else entry.kind.replace("_", " "), facts="; ".join(looked) or "nothing looked up", rules=rules_words)
        out = await self.brain.turn(f"approver:{approver}:{entry.id}", system, "Decide now.", as_json=True)
        m = re.search(r"\{.*\}", out["text"], re.S)
        try:
            verdict = json.loads(m.group(0)) if m else {}
        except ValueError:
            verdict = {}
        await asyncio.sleep(1.2 * self.pace)
        self.gw.emit("agent", agent="approver", speaker=approver, entry_id=entry.id, did="approved" if verdict.get("approve") else "rejected",
                     why=str(verdict.get("note", ""))[:200], saw=asks[-1]["message"] if asks else entry.say)
        if entry.status == "pending_approval":
            self.gw.decide(approver, entry.id, bool(verdict.get("approve", False)), str(verdict.get("note", ""))[:200])

    def _read(self, text: str) -> float:
        return self.pace * min(6.0, 1.0 + len(text) / 28)      # long enough to read the bubble

    # ------------------------------------------------------------------ the job
    async def _opening(self, heard: dict[str, str]) -> None:
        """Run the story's opening non-speech steps (OPENING_STEPS) the way the recorded version does, e.g. Lakshmi
        correcting a count in ERPNext. When that makes the plant tell someone in the cast something, Audrey's agent
        says it to them first, unprompted, and they react to it as their first turn."""
        from . import stories
        for st in self.story["steps"]:
            if st.get("who") and st.get("text"):
                return                               # the first spoken line: from here the agents play
            if not any(k in st for k in OPENING_STEPS):
                continue
            if self.gate:
                await self.gate()
            mark = len(self.gw.events)
            list(stories.beats(self.gw, st, {}))     # on the loop, as the recorded runner runs it (gateway listeners expect that)
            told: dict[str, list[str]] = {}
            for ev in self.gw.events[mark:]:
                if ev["type"] == "notify":
                    for person in ev.get("to", []):
                        if person in self.cast:
                            told.setdefault(person, []).append(ev["message"])
            for person, messages in told.items():
                heard[person] = "Audrey called you, unprompted: " + await self.audrey_answers(
                    person, "PLANT NOTICE: " + " ".join(messages), first=True)

    async def play(self) -> None:
        if VOICE_DIR.exists():
            for f in VOICE_DIR.glob("*.wav"):       # the last job's voices
                f.unlink(missing_ok=True)
        self.heard_until = asyncio.ensure_future(asyncio.sleep(0))
        heard = {w: "Start your work now. Say your first line, or WAIT if your job says to wait." for w in self.cast}
        await self._opening(heard)
        done: set[str] = set()
        quiet = 0
        for _ in range(MAX_ROUNDS):
            spoke = False
            for who in self.cast:
                if who in done:
                    continue
                if self.gate:
                    await self.gate()
                self.gw.emit("voice", speaker=who, state="listening")
                line = await self.worker_says(who, heard[who])
                heard[who] = "Nothing new has happened. Carry on with your job, or WAIT."
                # "Thik hai. WAIT" / "Bhej do. DONE": the words are said, the token is the signal
                token = re.search(r"\b(WAIT|DONE)\b\W*$", line)
                line = line[:token.start()].strip(" .,-") if token else line
                if token and token.group(1) == "DONE":
                    done.add(who)
                if line:
                    await self.heard_until
                    self.gw.emit("voice", speaker=who, state="listening")
                    self.turns += 1
                    await self.say(who, "worker", line)
                if not line or (token and token.group(1) == "WAIT"):     # nothing for Audrey to act on
                    self.gw.emit("voice", speaker=who, state="waiting")
                    spoke = spoke or bool(line)
                    continue
                spoke, mark = True, len(self.gw.events)
                self.gw.emit("voice", speaker=who, state="thinking")
                heard[who] = "Audrey said: " + await self.audrey_answers(who, line)
                # an approval that is now waiting goes to the approver agent
                for e in [e for e in self.gw.entries.values() if e.status == "pending_approval"]:
                    await self.approver_decides(e)
                    if e.status != "pending_approval" and e.speaker in self.cast:
                        heard[e.speaker] = "Audrey said: " + await self.audrey_answers(e.speaker, f"PLANT NOTICE: {e.say}")
                # what the plant told a colleague because of this (the forklift driver hears about a new pick)
                for ev in self.gw.events[mark:]:
                    if ev["type"] != "notify":
                        continue
                    for other in ev.get("to", []):
                        if other in self.cast and other != who and other not in done and not any(e.id == ev.get("entry_id") and e.speaker == other for e in self.gw.entries.values()):
                            heard[other] = "Audrey said: " + await self.audrey_answers(other, f"PLANT NOTICE: {ev['message']}")
            # Nobody spoke this round: story time moves on, and the plant's watcher may find a missed check-in.
            # Then Audrey speaks first, to the person it concerns.
            if not spoke and self.clock is not None and hasattr(self.clock, "t"):
                self.clock.t += timedelta(minutes=6)
                # a worker who is waiting for time to pass (the blower runs ten minutes) must hear that it did,
                # or they wait forever and the job ends unfinished; nothing else is said for them
                for w in self.cast:
                    if w not in done and heard[w].startswith("Nothing new"):
                        heard[w] = (f"Six minutes have passed; it is now {self.clock.t:%H:%M}. "
                                    "Carry on with your job if what you were waiting for is done, or WAIT.")
            mark = len(self.gw.events)
            self.gw.watch()
            for ev in self.gw.events[mark:]:
                if ev["type"] == "notify" and ev.get("role") is None and not ev.get("entry_id"):
                    for person in ev["to"]:
                        if person in self.cast and person not in done:
                            heard[person] = "Audrey called you, unprompted: " + await self.audrey_answers(person, f"PLANT NOTICE: {ev['message']}", first=True)
                            spoke = True
            quiet = 0 if spoke else quiet + 1
            if len(done) == len(self.cast) or quiet >= 3:
                return
