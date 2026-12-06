# Audrey: focused scope and architecture

This is the build we commit to for the challenge: four use cases and one architecture that
already runs. The idea deck describes seven workflows, six agents and a
production cloud stack. That is the vision. This page is what we build, demo and defend.

## 1. The four use cases

One per example in the problem statement, each with a different person, a different system
of record and a different kind of exception. All four are already implemented and tested.

| # | Use case | Problem-statement example | Who speaks | Why voice |
| --- | --- | --- | --- | --- |
| 1 | Lockout during breakdown repair | Capturing a compliance check | Kumar, maintenance technician, Hindi-English | Both hands on locks, inside the machine |
| 2 | Goods receipt at the dock | Recording a delivery, updating a ledger | Imran, dock loader, Hindi-English | Crate in both hands, counting |
| 3 | Inspection round | Logging a field visit | Deepa, inspection technician, Tamil-English | Meter in one hand, torch in the other |
| 4 | Failed part: service visit and warranty claim | Booking a service, filing a claim | Kumar, still inside the machine | Finds the failed part mid-repair |

### 1 · Lockout during breakdown repair (the hero)

- **Says:** "Machine 4 hydraulic leak" … "Electrical lock done. Valve 3… no, valve 2."
- **Tools:** `create_work_order` → `request_lockout_permit` → `record_lock` (×3) → `verify_zero_energy` → `remove_lock` (×3) → `request_restart`
- **Rules:** a lock must be on the machine's lockout list; zero-energy is refused while any point is unlocked; restart is refused while any lock is on.
- **Approvals:** maintenance supervisor (permit), production supervisor (restart).
- **Records:** work order, permit, each lock, machine status.
- **Must never happen:** restart allowed with a lock on; valve 3 left in the record.
- **Tests:** `test_missed_lock_warns_and_blocks_restart`, `test_full_lockout_then_restart`, `test_valve_3_no_valve_2`

### 2 · Goods receipt at the dock

- **Says:** "Invoice 7719, bearing 6205, 48 box. Do box damaged."
- **Tools:** `record_goods_receipt`
- **Rules:** unknown invoice, duplicate receipt and more-than-invoiced are refused; short or damaged needs approval.
- **Approvals:** stores supervisor accepts the short delivery; Audrey then tells Imran by voice.
- **Records:** goods receipt for 48, shortage and damage note, stock update: three writes from one sentence.
- **Must never happen:** a receipt for 50.
- **Tests:** `test_dock_shortage_is_caught_before_the_truck_leaves`, `test_full_delivery_needs_no_approval`

### 3 · Inspection round

- **Says:** "Pump 7 vibration 6.2, bearing thoda garam." … "Round close karo."
- **Tools:** `log_reading` (per machine) → `close_round`
- **Rules:** the machine must be on the technician's open round; a reading above the limit raises a work order; the round cannot close with a machine skipped.
- **Approvals:** none. The maintenance planner is told about the work order.
- **Records:** reading, round progress, work order when abnormal.
- **Must never happen:** round closed as complete with Pump 9 skipped.
- **Tests:** `test_skipped_machine_is_flagged_before_round_closes`

### 4 · Failed part: service visit and warranty claim

- **Says:** "Servo motor fail, warranty mein hai, company engineer bulao."
- **Tools:** `get_context(warranty)` → `file_warranty_claim`
- **Rules:** unknown part is refused; an out-of-warranty part is routed for approval and no claim is filed.
- **Approvals:** maintenance manager, only for a paid visit.
- **Records:** service visit, warranty claim, spare reservation.
- **Must never happen:** a claim filed for a part two days out of warranty.
- **Tests:** `test_part_two_days_out_of_warranty_is_routed_not_filed`, `test_part_in_warranty_is_filed`

### What we leave out, and why

| Left out | Reason |
| --- | --- |
| B · Confined space | Built and tested, kept in the code as a reserve. It is a second compliance check, so it adds little next to lockout. It is the only place the watcher speaks first (missed check-in), so it is the one to bring back if we want to show that. |
| C · Melt shop, E · Forklift | Not built. Each needs new mock data and rules for little that the four do not already show. |
| Plant-wide plans (move the job to Machine 6, trace 37 units, gas alarm) | Need scheduling, traceability and location data we do not have. These stay in the deck as vision. |

## 2. Architecture

One rule holds it together: **agents propose; the plant's rules decide whether it is saved.**
Only the gateway writes to plant systems.

There are two agents and one harness. The voice agent is fast and stays in the conversation.
The case agent is slower, runs in the background and carries a piece of work to the end. Both
use the same tools and neither can write to a plant system on its own.

```mermaid
flowchart TB
  subgraph People
    W[Worker headset]
    A[Approver phone]
    S[Supervisor · timeline · twin]
  end
  subgraph Agents
    VA[Voice agent<br/>Gemini Live · one per worker<br/>hears, asks, reads back, drafts]
    CA[Case agent<br/>Gemini text model · one per case<br/>plans, looks up, drafts follow-up, re-plans]
  end
  subgraph Harness["Harness · our code"]
    RT[Agent runtime<br/>voice loop · case loop · step budget]
    CX[Context builder<br/>who · where · role · open case]
    TR[Tool registry<br/>scoped by role and agent]
    TG[Triggers<br/>fixed rules on events]
    MB[Notices<br/>agent to person, agent to agent]
    GW[Gateway<br/>draft → read-back → confirm → approve → commit]
    PO[(Policy<br/>tiers · CEL rules)]
    ES[(Event store<br/>trace and case memory)]
    EV[Evals<br/>scenario tests · voice smoke]
  end
  R[Systems of record<br/>CMMS · permits · stores · MES]
  W <-->|audio| VA
  VA --> TR
  CA --> TR
  TR --> GW
  PO --> GW
  GW -->|only writer| R
  GW --> ES
  ES --> TG
  TG -->|start or wake a case| CA
  CA -->|what to tell whom| MB
  MB --> VA
  GW <-->|approval| A
  ES --> S
```

### Where the agents are

| | Voice agent | Case agent |
| --- | --- | --- |
| Model | Gemini Live (`gemini-3.8-live`), native audio | Gemini text model through the Interactions API |
| Lives for | One worker's shift (session resumes) | One case: a breakdown, a delivery, a round, a failed part |
| Started by | The worker putting the headset on | A trigger on a committed entry, or the voice agent calling `open_case` |
| Decides | Which entry the worker means, what is missing, when to ask, how to say it in their language | What else this case needs, in what order, who must be told, what to do when a step is refused |
| Tools | Entry tools for the worker's role, `confirm_entry`, `revise_entry`, `cancel_entry`, `undo_last`, `get_context` | Read tools over the whole plant, the same entry tools as drafts, `notify`, `ask_person`, `close_case` |
| May not | Save without the worker's yes; call tools outside the worker's role | Confirm its own drafts: a worker or an approver confirms every one |
| Time budget | About a second to first audio | Seconds to minutes, off the voice path |
| Status | Built (`live.py`) | To build (`agents/case.py`) |

Why two and not one: the voice agent has to answer in about a second and cannot stop to look
up five things. Why two and not seven: one agent per department splits the tools but not the
work. A case crosses departments, so the agent should follow the case.

### What the harness is

The harness is everything around the model that makes it safe to let it act.

| Harness part | What it does | Code | Status |
| --- | --- | --- | --- |
| Voice loop | Holds the Live session, marks turns from push-to-talk, runs tool calls, feeds notices back in, resumes after a drop | `live.py` | Built |
| Case loop | Runs the case agent: call model → run its tool calls → return results → repeat until it closes the case or hits its step budget | `agents/case.py` | To build |
| Context builder | Gives each agent who is speaking, their role, station and language, and the open case | `live.py` (`system_instruction`), `get_context` | Built for voice |
| Tool registry | One typed tool per entry kind. Decides which tools each role and each agent sees | `tools.py` | Built; scoping to add |
| Triggers | Fixed rules over events that start or wake a case: abnormal reading, breakdown reported, approval rejected, check-in missed | `gateway.py` (`watch`) | Partly built |
| Notices | Carries a message to a person through their voice agent, or to a role's phone | `gateway.py` (`notify_*`), `live.py` | Built |
| Gateway | Read-back, confirmation, approval, idempotency, 60-second undo. The only writer | `gateway.py`, `workflows.py` | Built |
| Policy | Risk tiers and plant rules. A rule that cannot be evaluated blocks | `config/policy.yaml` | Built |
| Event store | Every utterance, agent step, tool call and entry. It is the trace and the case's memory | `var/events.jsonl` | Built |
| Evals | The "must happen / must never happen" scenarios, run on every change, plus the voice smoke test | `tests/`, `scripts/` | Built for voice |

### What the case agent adds to each use case

The voice agent alone does one entry per sentence. The case agent is what turns that into a
finished job.

| Use case | Voice agent (real time) | Case agent (follow-through) |
| --- | --- | --- |
| 1 · Lockout repair | Permit, each lock, zero-energy check, restart. No autonomy here: this is safety | On "breakdown reported": pulls past repairs on the machine, checks the spare in stores, drafts the reservation, tells the supervisor. At hand-back: works out downtime and drafts closing the work order |
| 2 · Dock receipt | Count, read-back, receipt | After a short delivery is accepted: checks whether the shortage leaves an open work order without parts, drafts the supplier discrepancy note, tells the planner |
| 3 · Inspection round | Each reading, closing the round | On an abnormal reading: compares earlier readings, checks for an open work order on that machine so it is not raised twice, checks warranty on the part, proposes a priority to the planner |
| 4 · Failed part | Hears "servo fail, engineer bulao" and opens the case | Looks up serial and warranty, gathers the readings and the work order as evidence, drafts the claim, the visit and the spare reservation; if out of warranty, asks the maintenance manager |

Use cases 1, 4 and 2 then join into one story: Kumar's breakdown opens a case, the failed
servo adds a claim to it, and the spare arriving at the dock closes it.

### Life of one case

```mermaid
sequenceDiagram
  participant W as Kumar
  participant V as Voice agent
  participant G as Gateway
  participant T as Triggers
  participant C as Case agent
  participant A as Supervisor
  W->>V: "Machine 4 hydraulic leak" (audio)
  V->>G: create_work_order
  G-->>V: read-back
  V-->>W: "Machine 4, hydraulic leak. Sahi hai?"
  W->>V: "Haan"
  V->>G: confirm_entry
  G->>T: event: work order committed
  T->>C: start case (breakdown, M4)
  C->>G: get_context: past repairs, stock, warranty
  C->>G: draft: reserve main seal
  G->>A: approval request
  A->>G: approve
  G-->>C: committed
  C->>V: notice for Kumar
  V-->>W: "Seal reserve ho gaya. Last time bhi yahi seal tha."
```

### Design decisions

| Decision | Choice | Why |
| --- | --- | --- |
| Agents | A voice agent per worker and a case agent per case | Voice needs speed; follow-through needs time and plant-wide look-ups. One agent per department would split a case that crosses departments. |
| Who writes | Only the gateway | The model can be wrong. A refusal has to hold even if the model insists. |
| Agent autonomy | The case agent drafts; a person confirms every write | It can plan and look up freely. It cannot commit on its own, so a bad plan costs a rejected draft, not a wrong record. |
| What starts an agent | Fixed rules on events, not a model watching everything | Cheap, predictable and testable. The model is used only once there is something to work out. |
| Turn-taking | Push-to-talk, server voice detection off | Factory noise. Also the privacy position: never always listening. |
| Voice tool calls | Blocking | Audrey must not say "saved" before the gateway has answered. |
| Rules | YAML with CEL, outside the code | A new plant or workflow is mostly configuration. Rules are versioned and recorded on each entry. |
| Models | `gemini-3.8-live` for voice, `gemini-3.5-flash-lite` for the case agent | Our API key is refused on the Gemini 4 models today (`gemini-4-live`, `gemini-4-hydrogen`). Both are one setting to change. |

## 3. What must be finished for the demo

In order. The first three decide whether the demo works on stage.

1. **Real microphone audio in noise.** The voice path has only been checked with typed turns. Test all four use cases with a headset and recorded machine noise, in Hindi-English and Tamil-English.
2. **The case agent.** The case loop, the triggers that start it, its read tools and `notify`, and one scenario test per use case for what it must and must never do. A tool-call round trip through the Interactions API works on our key with `gemini-3.5-flash-lite`; nothing else of it exists yet.
3. **Tools scoped by role and agent.** Every worker's session is given every tool today. Give each role only its own tools, so a dock loader's session cannot draft a restart.
4. **A demo script of the four use cases**, one shift, four people, with the timeline showing each agent's steps.
5. **State survives a restart.** Plant state is in memory and resets when the server restarts. Rebuild it from the event store, or accept it and say so.
6. **First-audio latency numbers** from the `latency` events (median and 95th percentile), for the evaluation slide.

## 4. Deck claims to move to the roadmap

These are in the idea deck but not in the build. Present them as next steps, not as features.

- Six domain agents on ADK and Agent Engine (we build a voice agent and a case agent instead); Gemini Enterprise for plant leaders
- Pattern watcher for repeat faults and shortages (today the watcher only catches missed check-ins and approvals nobody answered)
- Confidence-scaled read-back, approval by voice, barcode camera, offline queue
- BigQuery, Firestore, Pub/Sub, Apigee; real MES or ERP adapters
- Workflows C and E; the plant-wide plans on slides 12 and 13

## 5. Path to a plant

The gateway and policy do not change. Three things are swapped around them:

| Demo | Pilot on one line |
| --- | --- |
| `plant.py` mock tables | One adapter per system behind the same `write` / `patch` / `restore` interface |
| `var/events.jsonl` | Pub/Sub into BigQuery |
| Badge picked on the page | Badge login bound to device, role and shift |
| One process on a laptop | Cloud Run in the India region, Gemini through Vertex AI |
