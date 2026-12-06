# Audrey: from simulation to a real demo

Analysis of 6 Dec 2026. Three parts: what Audrey is today, where voice agents fit across industry, and how a real ERPNext makes the demo real. Facts about ERPNext and MCP were checked on the web today; anything from memory is marked *(unverified)*.

## 1. Where Audrey stands

**What is real today**

- The commit protocol (`gateway.py`, `workflows.py`, `config/policy.yaml`): 19 typed workflows, four risk tiers, CEL rules, read-back, named approver, separation of duties, idempotency, 60-second undo, an append-only event store and a watcher that makes Audrey speak first.
- The agents (`agents.py`): worker, Audrey and approver as separate Gemini conversations with no script, and a reliability score per scenario.
- The voice path (`live.py`): Gemini Live, push-to-talk, tool calls. Checked with typed turns only, never with a real microphone.
- The pages: Overview and six area pages with a 3D twin, approvals, talk and a full trace of each reply.

**What is simulated**

- Every system of record. `plant.py` is one in-memory dictionary seeded from `config/plant.yaml`; "MES", "CMMS", "ERP", "EHS" are labels on tables.
- The people. Workers and approvers are agents or recorded lines.
- The place. The 3D twin moves on events, not on sensors.

**Why it reads as "only simulation"**: a judge sees Audrey's own screen saying a record was written. Nothing outside Audrey changes. The fix is not more twin; it is a second, independent screen (a real ERP) that changes when someone speaks.

**The seam is already there.** `plant.py` says "swapping this class for real connectors is the pilot's job; nothing above it should change". Every write goes through `Plant.write` and returns a receipt, and only four call sites outside `plant.py` touch it. Reads are more spread out (each workflow's `facts()` reads plant tables), which shapes the options in part 3.

**Found on this machine**

- Docker 29.4 and Compose are installed; Docker Hub, GitHub, PyPI and npm are reachable; 6 GB RAM and 57 GB disk are free. ERPNext can run here.
- There is no `.env` and no Gemini key in the environment, so only Recorded mode runs on this machine. `live.py` also notes the key was refused on the newest Live model on 4 Dec.

## 2. Where voice agents fit across industry

### Six jobs a voice agent can do

| Job | What it means | Audrey today |
| --- | --- | --- |
| **Capture** | Spoken words become a governed record | Built (19 workflows) |
| **Guide** | Reads the next SOP step, trains a new joiner on the job | Partly (station checklist) |
| **Watch** | Notices a rule or pattern and speaks first | Built for missed check-ins |
| **Ask** | Answers a question with evidence from the systems | Basic (`get_context`) |
| **Listen** | Sits on a call or meeting and produces the record and the documents | Not built |
| **Act for** | Makes or takes the call itself (supplier, customer, candidate) | Not built |

Voice wins where at least one of these holds: hands and eyes are busy; the person does not type English; the record is lost unless captured in the moment; the conversation already is the data (calls, meetings); or the wait for a typed report costs money.

### By function

| Function | Use cases | Job | ERPNext record |
| --- | --- | --- | --- |
| **Production** | Step-by-step checklist, shift handover, downtime reason, output count, changeover | Capture, Guide | Job Card, Work Order, Downtime Entry |
| **Quality** | Defect at source, torque and dimension readings, hold and release, 8D draft, audit by voice | Capture, Watch | Quality Inspection, Non Conformance, Quality Action |
| **Maintenance** | Breakdown call, inspection round, repeat-fault warning, spares, service visit | Capture, Watch | Asset Repair, Asset Maintenance Log, Maintenance Visit |
| **Safety (EHS)** | Lockout, confined space, near miss, toolbox talk, evacuation broadcast | Capture, Watch | None in core: custom doctypes or Audrey's own store |
| **Stores and warehouse** | Goods receipt, put-away, pick and line-side delivery, cycle count, reorder alert | Capture, Watch | Purchase Receipt, Stock Entry, Pick List, Material Request, Stock Reconciliation |
| **Purchase** | Raise a request, chase a late PO by phone, compare quotes, supplier complaint | Capture, Act for | Material Request, RFQ, Supplier Quotation, Purchase Order |
| **Sales and CRM** | Call listened to and logged, lead and next step, quotation drafted, order booked from a dealer's voice note | Listen, Capture | Lead, Opportunity, Quotation, Sales Order |
| **Distribution and logistics** | Dispatch confirmation, proof of delivery by the driver, route exception, returns | Capture | Delivery Note, Shipment, Pick List |
| **After-sales and service** | Complaint intake in the customer's language, warranty check, field visit report | Listen, Capture | Issue, Warranty Claim, Maintenance Visit |
| **Finance** | Collections calls with promise-to-pay logged, expense by voice, invoice match exceptions read out for approval, "what is overdue?" | Act for, Ask | Payment Entry, Sales / Purchase Invoice, Payment Request |
| **Marketing** | Dealer and customer feedback calls summarised into themes, campaign follow-up calls, event lead capture | Listen | Campaign, Lead, Quality Feedback |
| **HR and training** | Attendance and leave by voice, induction and safety training in the worker's language with a spoken quiz, grievance intake, exit interview | Guide, Capture | HRMS app (separate): Leave Application, Attendance, Training Event |
| **Management** | "Why did Line 2 drop?", daily review spoken, meeting to actions and owners, approvals by voice on the move | Ask, Listen | Reports, Task, Project, Workflow Action |

### By sector

| Sector | Where voice lands first | Why |
| --- | --- | --- |
| Automotive and two-wheeler | End-of-line quality, torque traceability | Serial traceability pushed by OEMs |
| Pharma | Batch record by voice, deviations | Gowned hands; every step must be recorded |
| Food and beverage | Critical-control-point logging, cleaning records | Wet, gloved, time-stamped checks |
| Textiles and apparel | Loom downtime, defect codes | Migrant crews, many languages |
| Electronics | Inspection defects, component shortages | Fast lines, both hands on the board |
| Steel, cement, process | Permits, hazard broadcast, heavy maintenance | Safety first; PPE rules out screens |
| Warehousing and 3PL | Voice picking, receiving, cycle count | Proven category (voice picking), now with reasoning |
| Construction and infrastructure | Daily site report, material received, safety observation | No desks on site |
| Energy and utilities | Field inspection rounds, switching logs, outage calls | Lone workers, remote assets |
| Mining, oil and gas | Permit to work, shift log | High-risk, gloves, poor connectivity |
| Healthcare | Nursing handover, ward stock, theatre checklist | Sterile hands |
| Retail and distribution | Dealer orders by voice note, store stock check, van sales | Small shops order by phone already |
| Agriculture and dairy | Collection-centre intake, farmer advisory | Low literacy, local language |
| Field service | Visit report, parts used, next visit | Engineer is inside the machine |
| Banking, insurance | Collections, claim intake, KYC call notes | Calls are already the workflow |
| Hospitality and facilities | Housekeeping status, maintenance tickets | Walking staff, no terminal |

**The point for the pitch**: the floor is the hard case (noise, mixed language, safety). The same commit protocol covers the office with easier audio. One engine, two front doors: the headset on the floor and the call or meeting in the office.

## 3. ERPNext: what is true today

- **ERPNext v16 is current.** The quick-start compose file (`frappe_docker/pwd.yml`) pins `frappe/erpnext:v16.62.0`, serves on port 8080, login `Administrator` / `admin`, 11 containers, roughly 4 GB RAM. It is labelled for short evaluation only and cannot take extra apps (so no HRMS on it).
- **Frappe v16 has an MCP server built in** at `/api/v2/mcp` (Streamable HTTP, `Authorization: token key:secret`, 13 generic tools: search doctypes, get schema, list / get / create / update / delete document, call method). It runs with the API user's permissions. The community servers a teammate may have found (rakeshgangwar, appliedrelevance) are older and little maintained; Frappe Assistant Core is the richest (reports, workflow approvals) but AGPL, OAuth-first, and cannot be installed on the quick-start image. One check left: confirm the endpoint answers on the 16.62 image.
- **Gemini Live does not run MCP tools by itself.** The SDK only auto-executes MCP in `generate_content`. In a Live session the app must execute the call and send the tool response, which is what `tools.py` already does.
- **v16 has no demo-data generator.** A seed script is needed (items, suppliers, BOM, workstations, purchase order, serial numbers).
- **Other pieces that matter**: REST (`/api/resource/<DocType>`), Workflows with role-based approval states, and Webhooks with an HMAC signature, which is the only push channel from ERPNext to an outside app.
- **Not unique**: phone agents that write leads into ERPNext, and text chat assistants on ERPNext, already exist. **Not found anywhere**: real-time speech-to-speech on the shop floor, in mixed Indian languages, with rule-gated writes and named approvals into a live ERP.

### How Audrey's workflows map onto ERPNext

| Audrey workflow | ERPNext document | Fit |
| --- | --- | --- |
| `record_goods_receipt` | Purchase Receipt against a Purchase Order, damaged boxes as rejected quantity | Excellent: stock ledger moves on screen |
| `request_line_pick`, `confirm_line_delivery` | Material Request, Stock Entry (transfer stores to line-side warehouse) | Excellent |
| `reserve_spares` | Material Request or Stock Reservation Entry | Good |
| `record_step`, `release_bike` | Job Card, Quality Inspection with min / max readings, Serial No | Good: "torque in range" is native |
| `file_warranty_claim` | Warranty Claim, Maintenance Visit, Serial No warranty date *(field name unverified)* | Excellent |
| `move_job` | Work Order / Job Card workstation | Good |
| `create_work_order` (breakdown) | Downtime Entry (light) or Asset Repair (needs assets set up) | Fair |
| `log_reading`, `close_round` | Asset Maintenance Log, or a custom doctype | Fair |
| Lockout and confined-space permits | None in core. Custom doctypes created over REST *(unverified on the quick-start image)*, or kept in Audrey | Weak |
| Approvals | ERPNext Workflow; the approver clicks in ERPNext, a webhook tells Audrey | Good |

## 4. Every way this can work

| # | Option | What the audience sees | Effort | Risk |
| --- | --- | --- | --- | --- |
| **A** | **Write-through.** Keep the plant model for rules; every committed receipt also creates the matching ERPNext document. Seed both from one file. | Split screen: someone speaks, the Purchase Receipt and stock level appear in ERPNext | 2 to 3 days | Low. Two copies of the truth; say so |
| **B** | **ERPNext as the record.** Rules read facts live from ERPNext; `plant.py` becomes an adapter. | Change stock in ERPNext by hand, and Audrey's next answer and next rule decision change | 5 to 7 days for three or four workflows | Medium: every `facts()` must be rewritten |
| **C** | **ERP speaks first.** ERPNext webhooks feed Audrey's watcher. | A clerk edits a PO or stock drops below reorder in ERPNext; Audrey tells the right person aloud | 1 day on top of A | Low |
| **D** | **Approve in the ERP.** Tier-3 entries wait on an ERPNext Workflow state. | Supervisor approves inside ERPNext; the worker hears it | 1 to 2 days | Medium (workflow setup) |
| **E** | **Leaders ask.** A read-only agent on the built-in MCP answers open questions. | "Which supplier short-shipped this month?" answered from live ERP data, with document links | 1 to 2 days | Low for reads |
| **F** | **Business desk.** New office workflows through the same gateway: lead, quotation, sales order, payment follow-up. | A salesperson says the order aloud; the Sales Order appears, a discount above limit goes to the manager | 2 to 3 days per pair of workflows | Low |
| **G** | **Listen.** A recorded or live sales / supplier call is heard; Audrey proposes the CRM entries and a draft quotation for one-click approval. | The "monitor calls, make decision-ready documents" idea | 3 to 4 days | Medium: long audio, drafting quality |
| **H** | **Camera, light.** A photo of the invoice or label fills the draft; voice confirms. | Phone photo, then "48 box, do damaged" | 2 days | Medium. Full camera monitoring: leave out |
| **I** | **Raw MCP writes.** Give the voice model `create_document` directly. | Anything works by voice | 1 day | **Do not**: it throws away the rule that Gemini proposes and the protocol decides, and is what others already show |

**The rule for MCP**: reads through MCP (tier 0, read-only user), writes only through typed workflows and the gateway. That is the difference between Audrey and "a chatbot connected to an ERP", and it is worth one slide.

## 5. Recommended demo: one order, start to finish, in a real ERP

Split screen. Left: Audrey (area page, trace of each reply). Right: ERPNext, untouched by the presenter, changing as people speak.

1. **Sales** (office, English-Hindi): "Sharma Motors, 200 housing covers, Friday." A Sales Order appears. Discount above the limit waits for the sales manager. *(F)*
2. **Dock** (Hindi-English): "Invoice 7719, bearing 6205, 48 box, do damaged." A Purchase Receipt for 46 accepted and 2 rejected appears against the PO for 50; the stores supervisor approves in ERPNext; stock moves. *(A, D)*
3. **Line** (Hindi-English): a fitter skips the torque step; Audrey stops the release; the reading is recorded in a Quality Inspection. *(A)*
4. **Breakdown** (Tamil-English): servo motor fails; Audrey finds the serial in warranty; Warranty Claim and Maintenance Visit appear. *(A)*
5. **ERP speaks first**: someone lowers the M8 bolt stock in ERPNext; Audrey tells the forklift driver and raises the Material Request. *(C)*
6. **The MD asks**: "Why will the Sharma order be late?" Audrey answers from the live records: short delivery, two-hour breakdown, with links. *(E)*

Lockout and confined space stay as they are, on Audrey's own store, shown as "safety records ERPs do not have". That is honest and it is a strength.

### Build order

| Stage | Work | Days |
| --- | --- | --- |
| 1 | ERPNext up in Docker, API user, seed script, confirm MCP endpoint | 1 |
| 2 | Option A for goods receipt, line pick, warranty claim; document links in the Timeline | 2 |
| 3 | Webhook in, Audrey speaks first (C); approval inside ERPNext (D) for the dock | 2 |
| 4 | Two office workflows (F) and the leader's question (E) | 2 to 3 |
| 5 | Rehearse with a real microphone; record a fallback video | 1 |
| Stretch | Call listening (G), invoice photo (H) | 3 to 5 |

Stages 1 and 2 alone already answer "is it real?". If time is short, stop there and add C.

### Risks to settle first

- **Gemini key**: none on this machine, and the newest Live model refused the team's key on 4 Dec. Without it there is no live voice, only replay.
- **Real microphone**: never tested. This matters more than any ERP work.
- **ERPNext mandatory fields**: Purchase Receipt and Quality Inspection need company, warehouse, item and supplier set up correctly; the seed script is where the time goes.
- **Two truths in option A**: a hand edit in ERPNext does not reach Audrey's rules unless C or B is built. Do not claim otherwise.
- **Demo network**: ERPNext is local, so Google-hosted agents cannot reach its MCP endpoint; local function calling is needed.
