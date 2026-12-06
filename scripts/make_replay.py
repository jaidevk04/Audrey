"""Make the replay audio for the six demo scenarios and the plant area scenarios, once, so replay works without an API key.

    .venv/bin/python scripts/make_replay.py --list      # show the lines, call nothing
    .venv/bin/python scripts/make_replay.py             # translate + voice what is missing (needs GEMINI_API_KEY)

Each demo story is played headless on the same story clock the server's runner uses, so every line
here is exactly what the runner will say. Audrey's lines are the plant rules' messages in English;
they are translated into the worker's language (as the live voice does) and voiced. The worker's own
lines are voiced as written. Output: replay/index.json and replay/audio/*.mp3.
"""

from __future__ import annotations

import argparse
import concurrent.futures as cf
import io
import json
import subprocess
import sys
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from audrey import stories  # noqa: E402
from audrey.gateway import Gateway  # noqa: E402

TEXT_MODEL = "gemini-3.5-flash-lite"
TTS_MODEL = "gemini-3.8-flash-lite-tts"
AUDREY_VOICE = "Aoede"
WORKER_VOICES = {"priya": "Kore", "deepa": "Leda", "imran": "Puck", "kumar": "Charon", "suresh": "Fenrir", "sunita": "Leda", "raju": "Fenrir", "asha": "Leda", "manoj": "Puck"}
LANG = {"Hindi-English": ("hi-IN", "Hindi-English (Hinglish)"), "Tamil-English": ("ta-IN", "Tamil-English (Tanglish)")}


def lines() -> list[dict]:
    doc = stories.load()
    phrases = doc.get("confirm_phrases", {})
    out, seen = [], set()
    # the six demos first, then the scenarios on the plant area pages (stories with `area:`)
    for s in sorted((s for s in doc["stories"] if s.get("demo") or s.get("area")), key=lambda s: s.get("demo", 99)):
        clock = stories.StoryClock(s.get("start", "09:00"))
        gw, ctx = Gateway(clock=clock), {}
        for step in s["steps"]:
            clock.advance(step)
            for b in stories.beats(gw, step, ctx, phrases):
                if b["kind"] not in ("worker", "audrey"):
                    continue
                key = stories.replay_key(b["kind"], b["who"], b["text"])
                if key in seen:
                    continue
                seen.add(key)
                out.append({"key": key, "who": b["kind"], "speaker": b["who"], "text": b["text"], "story": s["id"],
                            "language": gw.plant.people[b["who"]].get("language", "English")})
    return out


EXAMPLES = {
    "Hindi-English": """Examples (Hindi-English):
English: Hydraulic valve 2 locked on Moulding Machine 4. Correct?
Spoken: Moulding Machine 4 pe hydraulic valve 2 lock ho gaya. Correct?
English: Lock off hydraulic valve 2 on Moulding Machine 4. Correct?
Spoken: Moulding Machine 4 pe hydraulic valve 2 ka lock hata diya. Correct?
English: Stop. Bike 2358 stays at Brakes: rear brake cable not recorded.
Spoken: Ruko. Bike 2-3-5-8 Brakes pe hi rahegi: rear brake cable record nahi hua.""",
    "Tamil-English": """The worker speaks Tamil mixed with English (Tanglish). Use Tamil words and Tamil grammar, never Hindi.
Examples (Tamil-English):
English: Pump 2 vibration 2.3. Correct?
Spoken: Pump 2 vibration 2.3. Correct-aa?
English: Pump 2 logged. 2 of 10 done. Next: Pump 3.
Spoken: Pump 2 log aayiduchu. 10-la 2 mudinjiduchu. Adutthu: Pump 3.
English: The round can't be closed. Not done yet: Pump 9.
Spoken: Round close panna mudiyaadhu. Innum Pump 9 pannala.""",
}


def translate(client, text: str, language: str) -> str:
    if language not in LANG:     # English speakers (the office) hear Audrey's line as written
        return text
    lang = LANG[language][1]
    it = client.interactions.create(model=TEXT_MODEL, input=f"""You translate what Audrey, a voice co-worker, says into a worker's headset on an Indian factory floor.
Translate the message into natural spoken {lang}, written in Latin script, as a calm, respectful colleague would say it.

Rules:
- Copy every number, serial and ID from the English message exactly; the examples' numbers are only examples.
- Translate faithfully. Keep every fact and the same meaning; add nothing (no greetings, no "arre", no "suno").
- Keep clock times exactly as written (09:06), never digit by digit. "Dropped at" a station means delivered or placed there (rakh diya), never that it fell.
- Keep part names, machine names, units, numbers and English words like "Correct?" as they are. Read serial and invoice numbers digit by digit with hyphens (1-0-4-1).
- A message ending in "Correct?" is Audrey reading back what the worker just said, so they can confirm it. Keep it a question about what was done; never turn it into an instruction.
- Only if the English message itself starts with "Stop." or "Do not enter." may the translation start with a stop word such as "Ruko." Never add a stop word anywhere else.

{EXAMPLES[language]}

Output only the spoken line.
English: {text}
Spoken:""")
    return it.output_text.strip().strip('"')


def same_numbers(english: str, spoken: str) -> bool:
    import re
    joined = re.sub(r"(?<=\d)[\s-]+(?=\d)", "", spoken)    # "S M - 8 8 4 1" and "1-0-4-1" read digit by digit
    found = set(re.findall(r"\d{3,}", spoken)) | set(re.findall(r"\d{3,}", joined))   # raw too: "2027-06-09" stays a date
    return set(re.findall(r"\d{3,}", english)) <= found


def voice(client, text: str, voice_name: str, language: str) -> bytes:
    code = LANG.get(language, ("en-IN", ""))[0]
    a = client.interactions.create(model=TTS_MODEL, input=text,
                                   generation_config={"speech_config": [{"voice": voice_name, "language": code}]})
    au = a.output_audio
    data = au.data if isinstance(au.data, (bytes, bytearray)) else __import__("base64").b64decode(au.data)
    return bytes(data)


def ffmpeg() -> str:
    """The system ffmpeg, or the one bundled with the imageio-ffmpeg package (dev dependency) where there is none."""
    import shutil
    found = shutil.which("ffmpeg")
    if found:
        return found
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()


def to_mp3(wav: bytes, dest: Path) -> float:
    with wave.open(io.BytesIO(wav)) as w:
        seconds = w.getnframes() / w.getframerate()
    subprocess.run([ffmpeg(), "-y", "-loglevel", "error", "-i", "pipe:0", "-ac", "1", "-b:a", "48k", str(dest)],
                   input=wav, check=True)
    return round(seconds, 2)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--list", action="store_true")
    args = ap.parse_args()
    todo = lines()
    index_f = ROOT / "replay" / "index.json"
    index = json.loads(index_f.read_text()) if index_f.exists() else {}
    if args.list:
        for ln in todo:
            print(f"{'have' if ln['key'] in index else 'MISS'} {ln['story']:16} {ln['who']:6} {ln['speaker']:7} {ln['text'][:90]}")
        print(len(todo), "lines,", sum(ln["key"] not in index for ln in todo), "missing")
        return
    from dotenv import load_dotenv
    from google import genai
    load_dotenv(ROOT / ".env")
    client = genai.Client(http_options={"api_version": "v1beta"})
    (ROOT / "replay" / "audio").mkdir(parents=True, exist_ok=True)

    def make(ln: dict) -> tuple[str, dict]:
        spoken = ln["text"]
        if ln["who"] == "audrey":
            for _ in range(3):      # a translation must keep every serial and number of the English line
                spoken = translate(client, ln["text"], ln["language"])
                if same_numbers(ln["text"], spoken):
                    break
            else:
                raise ValueError(f"translation changed a number: {ln['text'][:60]}")
        name = AUDREY_VOICE if ln["who"] == "audrey" else WORKER_VOICES.get(ln["speaker"], "Puck")
        wav = voice(client, spoken, name, ln["language"])
        rel = f"audio/{ln['key']}.mp3"
        secs = to_mp3(wav, ROOT / "replay" / rel)
        return ln["key"], {"spoken": spoken, "audio": rel, "seconds": secs, "who": ln["who"], "speaker": ln["speaker"],
                           "english": ln["text"], "story": ln["story"]}

    missing = [ln for ln in todo if ln["key"] not in index]
    with cf.ThreadPoolExecutor(max_workers=6) as pool:
        for fut in cf.as_completed([pool.submit(make, ln) for ln in missing]):
            try:
                k, rec = fut.result()
                index[k] = rec
                print(f"ok {rec['seconds']:5.1f}s {rec['speaker']:7} {rec['spoken'][:80]}")
            except Exception as err:  # noqa: BLE001 - keep going; a missing line just has no recording
                print("FAILED", str(err)[:160])
            index_f.write_text(json.dumps(index, ensure_ascii=False, indent=1))
    print(len(index), "lines in the replay index")


if __name__ == "__main__":
    main()
