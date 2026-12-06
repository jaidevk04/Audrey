<div align="center">

<br />

# 🎙️ Audrey

### The speaking factory — a voice co-worker that gets work done on the factory floor.

Workers say what they see, in their own language. Audrey understands, checks the plant's rules, asks a named person when it matters, and only then writes to the plant's own systems.

<br />

![Python](https://img.shields.io/badge/Python-3.11+-3776AB?style=flat-square&logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?style=flat-square&logo=fastapi&logoColor=white)
![Gemini Live](https://img.shields.io/badge/Gemini_Live_API-4285F4?style=flat-square&logo=google&logoColor=white)
![ERPNext](https://img.shields.io/badge/ERPNext-v16-0089FF?style=flat-square)
![Tests](https://img.shields.io/badge/tests-135_passing-2ea44f?style=flat-square)
![Hackathon](https://img.shields.io/badge/Build_with_Google_Gemini-Voice_%26_Conversational_AI-ea4335?style=flat-square)

<br />

**`Gemini suggests the action · the plant's rules decide whether it is saved`**

<br />

<img src="docs/images/moulding-twin.png" alt="Audrey — the moulding shop as a live 3D digital twin, with jobs to play, lockout board and approvals" width="100%" />

<sub><i>An area page: the live 3D twin on the left; the lockout board, approvals, talk and timeline on the right.</i></sub>

</div>

---

## The problem

Defects, breakdowns, shortages and hazards are **spoken** on the factory floor — in Hindi, Tamil, or a mix of both mid-sentence. But MES, ERP, quality and maintenance software expects **typed English at a desk**.

So what is said is lost. Faults repeat all shift, downtime is coded "other", near misses go unreported, and leaders read yesterday's numbers.

## What Audrey does

Audrey turns spoken words into **governed transactions**. A worker with both hands busy says a sentence; Audrey records it, acts, alerts and answers.

| | You say | Audrey does |
| --- | --- | --- |
| 🗣️ **Workers tell the factory** | *"Electrical lock done. Valve 3… no, valve 2."* | Checks each lock against the machine's lockout list, warns aloud if one is missing, blocks restart until every lock is off |
| 🔊 **The factory speaks back** | *(nothing — Audrey speaks first)* | Read-backs, proactive alerts and missed check-ins, to the right person, in their language |
| 📊 **Leaders ask the factory** | *"Why did the order slip?"* | An answer from live ERPNext, every fact linked to its source, nothing written |

> [!NOTE]
> Everything runs on a **simulated plant** by default (mock MES, CMMS, ERP and EHS), and can write to a **real ERPNext** beside it. Audrey **never writes to PLCs or machine controls** — a line stop is a request, and people act.

## How it stays safe

Gemini decides *what to do*. Deterministic code decides *whether it is allowed*. The model never writes to a plant system directly.

```
headset ──PCM──> server.py ──> live.py  (Gemini Live: push-to-talk, tool calls)
                                  │  typed draft
                                  ▼
                 tools.py ──> gateway.py ──> plant.py  (mock MES · CMMS · ERP · EHS)
                                  ▲                └──> ERPNext (optional, real)
                 config/policy.yaml
                 (risk tiers + CEL rules)
```

Every sentence passes the same **commit protocol** in `gateway.py`:

```
 Draft  ──>  Read back  ──>  Confirmed  ──>  Approval  ──>  Committed  ──>  Final
              "Sahi hai?"     "Haan"        tier 3, or        written to       60-second
                                            by rule           the systems      undo
```

| Safeguard | What it means |
| --- | --- |
| **Risk tiers** | Four tiers (ask · record · change · control) decide how much is read back and who must approve |
| **Typed drafts only** | Agents emit schema-checked drafts (Pydantic); never free text into a system |
| **Rules as code** | Plant rules are CEL expressions in `config/policy.yaml`; a rule that cannot be evaluated **blocks** |
| **Named approver** | Tier-3 actions need a person who is never the speaker (separation of duties) |
| **Re-checked on approval** | Rules run at confirm *and* again at approval, so a plant change while waiting stops the commit |
| **Idempotent writes** | One key per transaction — retries never create duplicates |
| **Undo** | "Undo that" within 60 seconds, by compensating write — corrections add versions, never overwrite |
| **Audit trail** | An append-only event store: who spoke, who confirmed, what was written, which rule fired |

## The demo — *One morning at Audrey Motors*

A commuter-motorcycle plant with six areas and a sales office. **Play the full demo** on the Overview runs one customer order through seven chapters in about ten minutes — **no Gemini key needed** (Recorded mode).

| # | Area | Chapter | What it shows |
| --- | --- | --- | --- |
| 1 | Office | The order comes in | Hinglish voice, discount rule, sales manager's approval, ERPNext Sales Order |
| 2 | Dock | The bearings arrive short | Camera reads the invoice, shortage caught, approval inside ERPNext, Purchase Receipt and stock |
| 3 | Moulding | The machine that makes the covers stops | Tamil-English, camera reads the serial, warranty rule, three ERPNext documents from one sentence |
| 4 | Line 1 | A step missed on the line | Quality stop, torque off the wrench, Quality Inspections and Non Conformance |
| 5 | Line 2 | ERPNext speaks first | A change in ERPNext — Audrey speaks first, refills through the rules |
| 6 | Tank | A stop nobody can talk past | Gas readings off the camera, a safety stop with no approval route |
| 7 | Office | The MD asks | An answer from live ERPNext, every fact linked, nothing written |

<div align="center">
  <img src="docs/images/overview.png" alt="Audrey overview — six plant areas as live cards, people on shift, jobs to play" width="100%" />
  <sub><i>Overview — six plant areas, who is on shift, what is waiting, and the jobs that can be played.</i></sub>
</div>

## Highlights

- 🎧 **Real-time voice** — Gemini Live with push-to-talk, tool calls and mid-sentence corrections.
- 🌐 **Code-switched speech** — built and demonstrated in Hindi-English and Tamil-English.
- 🤖 **Agent mode** — a worker agent, Audrey and an approver agent, each its own Gemini conversation with **no script**; the plant's rules decide the outcome. `scripts/reliability.py` scores every scenario across repeated runs.
- 📷 **Camera** — workers show Audrey an invoice, a nameplate, a torque wrench or a gas detector; she reads it, says it back, and the rules decide as always.
- 🧾 **Real ERPNext** — one sentence becomes the matching Sales Order, Purchase Receipt, Warranty Claim, Quality Inspection and more. And it works the other way: a change someone makes in ERPNext reaches the floor.
- 🏭 **3D digital twin per area** — modelled machines, steelwork and pipework, with Iso / Top / Close / Follow views. People walk to where their latest entry is about; nothing moves on a fact the server did not report.
- 🔌 **Works without a key** — recorded jobs play from cached audio, so the whole demo runs offline.
- 🔍 **Full trace of every reply** — heard → understood → looked up → rule → read back → approval → records written → who was told.

## Run it

Requires **Python 3.11+**.

```bash
uv venv && uv pip install -e ".[dev]"      # or: python -m venv .venv && pip install -e ".[dev]"
cp .env.example .env                        # optional: add GEMINI_API_KEY to enable live voice and agent mode
.venv/bin/python -m audrey.server           # http://localhost:8040/overview
.venv/bin/python -m pytest                  # every story, played through the real plant rules
```

> [!IMPORTANT]
> **No key? It still runs.** Without `GEMINI_API_KEY` the Recorded jobs and the full demo play normally. A key switches on live voice and Agent mode. **Live model calls can incur charges** with your provider.

> [!WARNING]
> **Never commit your `.env`.** It is in `.gitignore` — keep it there. Only `.env.example`, which holds no values, belongs in version control.

### Optional: a real ERPNext beside Audrey

```bash
git clone https://github.com/frappe/frappe_docker      # or just its pwd.yml
docker compose -p erpnext-demo -f pwd.yml up -d         # http://localhost:8080
.venv/bin/python scripts/erp_seed.py                    # setup wizard, API user + key into .env, seed data
scripts/erp_reset.sh                                    # before a demo: fresh empty site, reseeded
```

`ERP_SYNC=0` turns the link off and Audrey runs on her mock plant alone. Tests use an in-memory `FakeErp`, so they never touch a real ERPNext.

## Configuration

Copy `.env.example` to `.env`. Everything is optional.

| Variable | Purpose |
| --- | --- |
| `GEMINI_API_KEY` | Gemini Developer API key — enables live voice and Agent mode |
| `GOOGLE_GENAI_USE_VERTEXAI`, `GOOGLE_CLOUD_PROJECT`, `GOOGLE_CLOUD_LOCATION` | Use Vertex AI instead of an API key |
| `AUDREY_LIVE_MODEL`, `AUDREY_VOICE` | Model and voice for the headset |
| `AUDREY_AGENT_MODEL`, `AUDREY_AGENT_TTS`, `AUDREY_AGENT_VOICE` | Model, text-to-speech and on/off for Agent mode |
| `ERP_URL`, `ERP_API_KEY`, `ERP_API_SECRET` | Connection to a real ERPNext (filled in by `scripts/erp_seed.py`) |
| `ERP_SYNC` | `0` turns the ERPNext link off |
| `AUDREY_PORT` | Server port (default `8040`) |

## The pages

| Page | What it is |
| --- | --- |
| `/overview` | Start here. Six plant areas as live cards, who is on shift, approvals waiting, this session's totals |
| `/twin/<area>` | One area, live: the 3D twin and the people there; the area's own panel; **Approvals**, **Talk** and **Timeline**. The round button is Audrey — what she has carried out and what she is watching |

Six plant areas — `line-1` · `line-2` · `moulding` · `pump-house` · `tank` · `dock` — plus the `office` page for sales orders and the MD's questions.

## Project layout

| Path | Responsibility |
| --- | --- |
| `src/audrey/gateway.py` | The commit protocol: tiers, read-back, approval, undo, event store, watcher |
| `src/audrey/workflows.py` | Each workflow as a typed draft, the facts to look up, a read-back and the writes |
| `src/audrey/live.py` | Gemini Live session: push-to-talk, tool calls, camera frames |
| `src/audrey/agents.py` | Agent mode: worker, Audrey and approver agents |
| `src/audrey/plant.py` | The mock systems of record (MES, CMMS, ERP, EHS) |
| `src/audrey/erp/` | The ERPNext link: REST client, fake for tests, one module per demo step |
| `src/audrey/web/` | The UI: vanilla JavaScript, vendored three.js, self-hosted fonts, no build step |
| `config/` | `policy.yaml` (risk tiers, CEL rules), `plant.yaml` (seed data), `stories.yaml` (jobs and demo) |
| `replay/` | Cached audio so recorded jobs play without a key |
| `scripts/` | ERPNext seed and reset, replay audio, camera shots, reliability scoring, smoke tests |
| `tests/` | Every story played through the real plant rules |
| `docs/` | `ARCHITECTURE.md` and `DEMO-ANALYSIS.md` |

## Built, and not built yet

**Built**

- Workflows for lockout, confined-space entry, goods receipt, line-side delivery, inspection rounds and warranty claims, plus spares, moving a production order, and a repeat-fault check.
- Line 1 as a real station-by-station line: serials, checklists, "every step recorded" and "torque in range" rules.
- Six plant areas, a seven-chapter demo, agent mode, camera, and a two-way ERPNext link.

**Not built yet**

- Melt-shop workflow.
- The six domain agents on ADK (today one Live agent holds all tools).
- Confidence-scaled read-back, approval by voice, an offline queue, and barcode camera.
- The voice path is verified with typed turns; microphone audio, noise and Live mode on scenario pages are **not yet tested with a real microphone**.

## Limitations

- The plant is simulated: workers and approvers are agents or recorded lines, and the 3D twin moves on events, not sensors.
- There is no operator authentication. Do not expose the server to the internet.
- Audrey never writes to machine controls, and is not a safety system.

---

<div align="center">

Built for the **Build with Google Gemini: Voice &amp; Conversational AI Challenge** · team **May The Agents Be With You**

<sub>Gemini suggests. The plant's rules decide.</sub>

</div>
