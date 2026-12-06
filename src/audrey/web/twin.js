// /twin/<area>: one plant area, live. Left: the 3D twin of that area and the people there. Right: the approvals
// waiting in it, a line to Audrey (headset or typed) and the area's own timeline. The round button is Audrey:
// what she has carried out here and what she is watching. Everything comes from /api/state and /ws/events;
// approving, talking and playing a recorded job go through the same gateway as every other page.
import { $, el, live, post, decision, personName, roleWords, placeName, oneSentence, activity, voiceState, bikeStations, icon, chains,
  DOCSTATUS, docLink, erpDocs, erpChanges, changeTitle, erpMs } from "./common.js";
import { PLANT_AREAS, areaScope } from "./floor-layout.js";
import { areaPanel } from "./area-panels.js";

const AREAS = PLANT_AREAS;
const slug = decodeURIComponent(location.pathname.split("/")[2] || "");
const A = AREAS.find(a => a.id === slug) || AREAS[0];
if (A.id !== slug) history.replaceState(null, "", `/twin/${A.id}`);
const here = new Set(A.places), time = at => (at || "").slice(11, 19);
const esc = s => String(s ?? "").replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);

document.title = `Audrey · ${A.name}`;
$("title").textContent = A.name; $("tile").innerHTML = icon(A.icon); $("sub").textContent = A.sub; $("meta").textContent = "Plant · live";
document.documentElement.style.setProperty("--hh", `${document.querySelector("header").offsetHeight}px`);

// --------------------------------------------------------------- 3D scene
const cast = new Set();
let scene = null;
try {
  const { FloorScene } = await import("./floor3d.js");
  scene = new FloorScene($("stage"), { areas: [A.zone, "phone"], cast });
} catch (err) {
  console.warn("3D view unavailable", err);
  $("stage").append(el("div", "nogl", "The 3D view needs WebGL, which this browser has turned off. Everything in this area is still listed beside and below."));
}

// --------------------------------------------------------------- tabs
// the first tab is this area's own panel (area-panels.js): a checklist, a lockout board, a round, a permit...
const panel = areaPanel(A);
$("tab-area").innerHTML = `${icon(panel.ic)}${panel.tab}`;
const TABS = ["area", "approve", "talk", "time"];
function showTab(t) {
  for (const k of TABS) { $(`tab-${k}`).setAttribute("aria-selected", k === t); $(`tab-${k}`).tabIndex = k === t ? 0 : -1; $(`p-${k}`).hidden = k !== t; }
  try { sessionStorage.setItem("audrey-twin-tab", t); } catch {}
}
for (const k of TABS) $(`tab-${k}`).onclick = () => showTab(k);
document.querySelector(".tabs").addEventListener("keydown", e => {
  if (e.key !== "ArrowRight" && e.key !== "ArrowLeft") return;
  const i = TABS.findIndex(k => $(`tab-${k}`).getAttribute("aria-selected") === "true"), j = (i + (e.key === "ArrowRight" ? 1 : TABS.length - 1)) % TABS.length;
  showTab(TABS[j]); $(`tab-${TABS[j]}`).focus();
});
try { showTab(TABS.includes(sessionStorage.getItem("audrey-twin-tab")) ? sessionStorage.getItem("audrey-twin-tab") : "area"); } catch { showTab("area"); }

// --------------------------------------------------------------- scenarios for this area
// Each card is a recorded job from config/stories.yaml in which a step is missed. The server plays it through the
// real rules; the cards and the step bar only show where the runner is.
let state = null, stories = [], all = [], cards = new Map();
// the order to watch them in: a missed step, a refusal that holds, Audrey speaking first, one reading turned into a repair
const TOUR = ["bike-brake-miss", "low-oxygen", "tank-missed-checkin", "pump-high-vibration"];
fetch("/api/stories").then(r => r.json()).then(d => {
  all = d.stories; stories = d.stories.filter(s => s.area === A.id); demoDoc = d.demo || null;
  for (const s of stories.filter(x => x.group !== "demo")) {      // the full demo's chapters play only in demo mode
    const b = el("button", "job"); b.type = "button";
    b.innerHTML = `<span class="go"></span><b>${esc(s.title)}</b><small>${esc(s.miss || s.summary || "")}</small><span class="st"></span>`;
    b.onclick = () => runJob(s.id);
    $("jobs").append(b); cards.set(s.id, b);
  }
  if (state) drawRunner(state);
  const want = new URLSearchParams(location.search).get("play");      // "Start here" on the Overview opens the page and plays the job
  const how = new URLSearchParams(location.search).get("mode");
  if (want && cards.has(want)) { history.replaceState(null, "", location.pathname); const go = () => { if (!state || !mode) return setTimeout(go, 200); if (how === "recorded" || how === "agents") setMode(how); runJob(want); }; go(); }
  startDemo();
});

// --------------------------------------------------------------- the full demo
// /twin/<area>?demo=N plays chapter N of "One morning at Audrey Motors" (the `demo:` block in config/stories.yaml)
// on its own area page, recorded, then moves on to the next chapter's page; after the last, the Overview's recap.
let demoDoc = null, chapterN = 0, demoTimer = null, demoLeft = 0, demoStarted = false;
const chapterStory = n => all.find(x => x.id === demoDoc?.chapters[n - 1]?.story);
function startDemo() {
  chapterN = +new URLSearchParams(location.search).get("demo") || 0;
  const story = chapterN && chapterStory(chapterN);
  if (!story) { chapterN = 0; return; }
  if (story.area !== A.id) { location.replace(`/twin/${story.area}?demo=${chapterN}`); return; }
  $("jobs").hidden = true; $("demo").hidden = false; drawDemo();
  const go = () => {
    if (!state || !mode) return setTimeout(go, 200);
    demoStarted = true; setMode("recorded");
    const r = state.runner;
    if (r.story === story.id && (r.status === "playing" || r.status === "done")) return;   // a reload mid-chapter: carry on
    runJob(story.id);
  };
  go();
}
function drawDemo(s = state) {
  if (!chapterN || !demoDoc) return;
  const total = demoDoc.chapters.length, ch = demoDoc.chapters[chapterN - 1], story = chapterStory(chapterN), box = $("demo");
  const r = s?.runner, done = !!r && r.story === story.id && r.status === "done";
  const next = chapterN < total ? chapterStory(chapterN + 1) : null, nextHref = next ? `/twin/${next.area}?demo=${chapterN + 1}` : "/overview?demo=done";
  // a finished chapter moves on by itself after a short pause, unless someone chose to stay
  if (done && demoStarted && demoTimer === null) {
    demoLeft = 8;
    demoTimer = setInterval(() => { demoLeft -= 1; if (demoLeft <= 0) { clearInterval(demoTimer); location.href = nextHref; } else drawDemo(); }, 1000);
  }
  const counting = demoTimer !== null && demoTimer !== -1;
  const prog = demoDoc.chapters.map((c, i) => {
    const st = chapterStory(i + 1), n = i + 1, k = n < chapterN ? "done" : n === chapterN ? (done ? "done" : "now") : "next";
    return `<li data-state="${k}"><a href="/twin/${st.area}?demo=${n}" title="${esc(`${n}. ${st.title}`)}" aria-label="${esc(`Chapter ${n}: ${st.title}`)}">${n}</a></li>`;
  }).join("");
  const say = !done ? "" : next ? (counting ? `Next: ${next.title}, in ${demoLeft} s` : `Next: ${next.title}`)
    : (counting ? `That was the whole morning. The recap opens in ${demoLeft} s` : "That was the whole morning.");
  const html = `<div class="demo-head"><span class="demo-k">${icon("play")} ${esc(demoDoc.title)} · chapter ${chapterN} of ${total}</span>
      <b>${esc(story.title)}</b><span class="demo-sum">${esc(story.summary || "")}</span></div>
    <ol class="demo-prog" aria-label="Chapters">${prog}</ol>
    <ul class="demo-shows" aria-label="What this chapter shows">${(ch.shows || []).map(x => `<li>${icon("check")}${esc(x)}</li>`).join("")}</ul>
    <div class="demo-next" ${done ? "" : "hidden"}>
      <span class="st" data-tone="ok">${esc(say)}</span>
      <a class="btn primary" id="demo-go" href="${nextHref}">${next ? "Next chapter" : "See what the morning did"} ${icon("arrow")}</a>
      ${counting ? '<button type="button" class="ghost" id="demo-stay">Stay here</button>' : ""}
      <a class="btn ghost" href="/overview">Leave the demo</a>
    </div>`;
  if (box.dataset.html === html) return;                 // nothing changed: keep focus and hover where they are
  box.dataset.html = html; box.innerHTML = html;
  const stay = $("demo-stay"); if (stay) stay.onclick = () => { clearInterval(demoTimer); demoTimer = -1; drawDemo(); };
}
// agents (Gemini plays the worker, Audrey and the approver from the brief) or the recorded version
let mode = null;
function setMode(m) { mode = m; for (const b of $("mode").children) b.setAttribute("aria-pressed", b.dataset.mode === m); try { localStorage.setItem("audrey-mode", m); } catch {} }
for (const b of $("mode").children) b.onclick = () => { if (!b.disabled) setMode(b.dataset.mode); };
async function runJob(id) {
  const r = state?.runner, mine = r?.story === id && r.mode === mode;
  if (mine && r.status === "playing") return post("/api/runner", { action: "pause", story: id, mode });
  if (mine && r.status === "done") await post("/api/runner", { action: "restart", story: id, mode });
  const res = await post("/api/runner", { action: "play", story: id, mode });
  if (res.detail) { $("stepsbar").hidden = false; $("narration").textContent = res.detail; return; }
  scene?.setView("follow");                    // stay with the worker while the job plays
  showTab("time");                             // and show, step by step, what Audrey does with each thing said
}
function drawRunner(s) {
  if (!mode) { let saved = null; try { saved = localStorage.getItem("audrey-mode"); } catch {} setMode(s.live && saved !== "recorded" ? "agents" : "recorded"); }
  const agentsBtn = $("mode").children[0]; agentsBtn.disabled = !s.live; if (!s.live && mode === "agents") setMode("recorded");
  const r = s.runner, story = stories.find(x => x.id === r.story), agents = r.mode === "agents";
  for (const [id, b] of cards) {
    const on = id === r.story && r.status !== "idle", playing = on && r.status === "playing", done = on && r.status === "done";
    b.dataset.state = on ? r.status : ""; b.setAttribute("aria-pressed", playing);
    b.querySelector(".go").innerHTML = icon(playing ? "pause" : done ? "restart" : "play");
    const st = b.querySelector(".st");
    st.textContent = playing ? (agents ? `Agents working · ${r.step} said` : `Playing · step ${Math.min(r.step + 1, r.total)} of ${r.total}`) : done ? (r.error ? "Stopped" : "Finished · play again") : on ? "Paused" : "";
    st.dataset.tone = done ? (r.error ? "stop" : "ok") : "wait"; st.hidden = !on;
    b.setAttribute("aria-label", `${stories.find(x => x.id === id).title}. ${playing ? "Pause" : done ? "Play again" : "Play"}`);
  }
  // the bar over the scene: one mark per request, coloured by what the plant rules actually decided
  $("stepsbar").hidden = !story;
  if (!story) return;
  const marks = areaScope(s, A).entries.filter(e => !["superseded", "cancelled", "undone"].includes(e.status)), list = $("steps");
  while (list.children.length > marks.length) list.lastChild.remove();
  while (list.children.length < marks.length) list.append(el("li"));
  marks.forEach((e, n) => {
    const li = list.children[n], kind = { committed: "ok", blocked: "missed", rejected: "missed", expired: "missed", pending_approval: "approval" }[e.status] || "now";
    if (li.dataset.state !== kind) { li.dataset.state = kind; li.innerHTML = kind === "missed" ? icon("cross") : kind === "ok" ? icon("check") : `<span>${n + 1}</span>`; }
    li.title = `${personName(s, e.speaker)} · ${decision(e.status).word}: ${oneSentence(e.say)}`;
  });
  const last = marks[marks.length - 1], stopped = last && (last.status === "blocked" || last.status === "rejected");
  const scripted = [...story.steps.slice(0, Math.max(1, r.step))].reverse().find(st => st.note)?.note;
  $("narration").textContent = r.error ? `The agents stopped: ${r.error}` : agents
    ? (r.status === "done" ? "Finished. Every line, tool call and approval was decided by the agents; the plant rules decided what was saved."
      : stopped ? `Audrey stopped ${personName(s, last.speaker)}: ${oneSentence(last.say)}` : `Agents are playing this from a brief: ${story.miss || story.summary}`)
    : r.status === "done" ? story.steps[story.steps.length - 1].note || "Finished." : scripted || story.summary || "";
  $("stepsbar").dataset.tone = stopped && r.status !== "done" ? "stop" : "";
  // while Audrey is working something out, say so (the plant's rules are being checked, not nothing happening)
  const v = voiceState(s, new Set(Object.keys(s.people)));
  if (r.status === "playing" && v?.state === "thinking") $("narration").textContent = `Audrey is checking the plant's rules for ${personName(s, v.who)}…`;
  // the tour: when this job is over, offer the next one to watch
  const k = TOUR.indexOf(story.id), nxt = !chapterN && r.status === "done" && k >= 0 && all.find(x => x.id === TOUR[k + 1]), link = $("next");
  link.hidden = !nxt;
  drawDemo(s);
  if (nxt) { link.href = `/twin/${nxt.area}?play=${nxt.id}&mode=${r.mode}`; link.innerHTML = `Next: ${esc(nxt.title)} ${icon("arrow")}`; }
}

// --------------------------------------------------------------- what belongs to this area
function scope(s) {
  const sc = areaScope(s, A), ids = new Set(sc.entries.map(e => e.id)), onFloor = new Set(sc.floor);
  // on call for this area: whoever is asked to approve something here, or has decided something here
  const roles = new Set(sc.pending.map(e => e.approver_role));
  const call = Object.keys(s.people).filter(id => !onFloor.has(id) && (roles.has(s.people[id].role) || sc.entries.some(e => e.approver === id)));
  const events = s.events.filter(e => (e.entry ? ids.has(e.entry.id) : e.entry_id ? ids.has(e.entry_id) : onFloor.has(e.speaker)));
  return { ...sc, call, events };
}

// --------------------------------------------------------------- people here
function drawPeople(s, sc) {
  const list = $("people"); list.textContent = "";
  $("here-n").textContent = `· ${sc.floor.length} on the floor${sc.call.length ? `, ${sc.call.length} on call` : ""}`;
  for (const [ids, where] of [[sc.floor, "floor"], [sc.call, "phone"]]) for (const id of ids) {
    const p = s.people[id], act = activity(s, id), li = el("li");
    li.dataset.tone = act.tone; li.dataset.where = where;
    li.innerHTML = `<span class="av" aria-hidden="true">${esc(p.name.slice(0, 2))}</span><b>${esc(p.name)}<small>${esc(roleWords(p.role))}${where === "phone" ? " · on call" : ""}</small></b><span title="${esc(act.text)}">${esc(act.text)}</span>`;
    list.append(li);
  }
  if (!list.childElementCount) list.append(el("li", "empty", "Nobody is working in this area right now."));
}

// --------------------------------------------------------------- approvals
let approverSet = false;
const errors = {};
async function decide(id, approve) {
  delete errors[id];
  const res = await fetch(`/api/approvals/${id}`, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ approver: $("approver").value, approve }) });
  if (!res.ok) errors[id] = (await res.json().catch(() => ({}))).detail || "That did not go through. Try again.";
  refresh();
}
function drawApprovals(s, sc) {
  const sel = $("approver");
  if (!approverSet) {
    for (const [id, p] of Object.entries(s.people)) if (/supervisor|officer|manager|planner|leader/.test(p.role)) sel.add(new Option(`${p.name} · ${roleWords(p.role)}`, id));
    sel.onchange = refresh; approverSet = true;
  }
  // pick the person who is being asked, unless the viewer already chose someone
  if (!sel.dataset.chosen && sc.pending.length) { const who = Object.keys(s.people).find(id => s.people[id].role === sc.pending[0].approver_role); if (who) sel.value = who; }
  sel.oninput = () => (sel.dataset.chosen = "1");
  const me = sel.value, role = s.people[me]?.role, asks = Object.fromEntries(s.events.filter(e => e.type === "notify" && e.entry_id).map(e => [e.entry_id, e.message]));
  $("n-approve").textContent = sc.pending.length || "";
  const box = $("pending"); box.textContent = "";
  for (const e of sc.pending) {
    const card = el("div", "ask"), can = e.approver_role === role && e.speaker !== me;
    card.append(el("small", "", `${e.id} · ${e.kind.replaceAll("_", " ")} · from ${personName(s, e.speaker)} at ${placeName(s, e.location)} · ${time(e.pending_at || e.created_at)}`), el("p", "", asks[e.id] || e.say));
    const actions = el("div", "actions"), yes = el("button", "yes", "Approve"), no = el("button", "no", "Reject");
    yes.type = no.type = "button"; yes.disabled = no.disabled = !can; yes.onclick = () => decide(e.id, true); no.onclick = () => decide(e.id, false);
    actions.append(yes, no); card.append(actions);
    if (!can) card.append(el("span", "why", e.speaker === me ? "You can't approve your own request." : `This needs the ${roleWords(e.approver_role)}. Choose them above to decide.`));
    if (errors[e.id]) card.append(el("span", "err", errors[e.id]));
    box.append(card);
  }
  if (!sc.pending.length) box.append(el("p", "empty", "Nothing in this area is waiting for an approval. When Audrey needs a named person to agree to a risky step, it appears here."));
  const log = $("decided"); log.textContent = "";
  const done = s.events.filter(e => e.type === "decided" && sc.entries.some(x => x.id === e.entry_id)).reverse();
  for (const d of done) {
    const row = el("div", `row ${d.approve ? "ok" : "rejected"}`), en = sc.entries.find(x => x.id === d.entry_id);
    row.append(el("small", "", `${time(d.at)} · ${personName(s, d.approver)} ${d.approve ? "approved" : "rejected"} ${d.entry_id}`), el("div", "", oneSentence(en?.say || "")));
    log.append(row);
  }
  if (!done.length) log.append(el("p", "empty", "No decisions yet."));
}

// --------------------------------------------------------------- timeline: the work Audrey automated, and why
// One block per thing a worker said: what was heard, what Audrey understood, what she looked up, what the plant rules
// decided, who approved, which records were written in which system, and who was told. Between them, the times
// Audrey spoke first. All of it is the gateway's own events (chains() in common.js groups them).
const STEP_IC = { heard: "speech", seen: "camera", understood: "wave", tool: "gear", lookup: "eye", rule: "approve", stop: "stop", readback: "wave", approval: "hourglass", written: "clipboard", told: "bell", erp: "doc" };
const argWords = a => Object.entries(a || {}).map(([k, v]) => `${k.replaceAll("_", " ")} ${typeof v === "object" ? JSON.stringify(v) : v}`).join(", ");
const stepRow = (kind, label, text, tone = "") => `<li data-tone="${tone}"><span class="si">${icon(STEP_IC[kind])}</span><b>${esc(label)}</b><span>${text}</span></li>`;
function automated(s, sc) {
  const ids = new Set(sc.entries.map(e => e.id)), speakers = new Set([...sc.floor, ...sc.entries.map(e => e.speaker)]);
  const rows = chains(s, { steps: [...speakers].map(who => ({ who })) }).filter(r => ids.has(r.id));
  const first = s.events.filter(e => e.type === "utterance" && e.who === "audrey" && e.first && speakers.has(e.speaker));
  // a question: Audrey looked something up and answered, and nothing was written
  const asked = s.events.map((e, i) => ({ e, i })).filter(({ e }) => e.type === "tool_call" && e.name === "get_context" && speakers.has(e.speaker)).map(({ e, i }) => ({ at: e.at, speaker: e.speaker, topic: e.args.topic, ref: e.args.id,
    heard: [...s.events.slice(0, i)].reverse().find(u => u.type === "utterance" && u.who === "worker" && u.speaker === e.speaker)?.text,
    answer: s.events.slice(i).find(u => u.type === "utterance" && u.who === "audrey" && u.speaker === e.speaker),
    // a question answered from records (the office's order_delay): each record read, with its link
    found: s.events.slice(i + 1, i + 4).find(u => u.type === "lookup" && !u.entry_id && u.speaker === e.speaker)?.items || [] }));
  // the tool call Audrey chose for each request (the one made just before the plant announced it), and what the agents did
  for (const r of rows) {
    const i = s.events.findIndex(e => e.type === "understood" && e.entry_id === r.id);
    r.tool = [...s.events.slice(0, i)].reverse().find(e => e.type === "tool_call" && e.speaker === r.speaker && e.name !== "get_context");
    r.verdict = s.events.find(e => e.type === "agent" && e.agent === "approver" && e.entry_id === r.id);
  }
  const plain = s.events.filter(e => e.type === "agent" && e.agent === "audrey" && speakers.has(e.speaker)).map(e => ({ at: e.at, e,
    said: s.events.find(u => u.seq > e.seq && u.type === "utterance" && u.who === "audrey" && u.speaker === e.speaker),
    heard: [...s.events].reverse().find(u => u.seq < e.seq && u.type === "utterance" && u.who === "worker" && u.speaker === e.speaker)?.text }));
  const records = rows.flatMap(r => r.written), told = new Set(rows.flatMap(r => r.told.flatMap(t => t.to)));
  // changes people made in ERPNext that concern this area: named for it, or told to someone working here
  const changes = erpChanges(s).filter(c => c.area === A.id || c.told.some(t => (t.to || []).some(p => speakers.has(p))));
  return { rows, first, asked, plain, records, changes, erpDocs: erpDocs(s, ids), systems: new Set(records.map(r => r.system)), told,
    approvals: rows.filter(r => r.decided).length, stopped: rows.filter(r => r.rules && !r.rules.passed).length, safety: rows.filter(r => r.rules && !r.rules.passed && r.rules.safety).length };
}
function chainBlock(r, s) {
  const st = decision(r.final || (r.pending ? "pending_approval" : r.readback ? "read_back" : "")), stopped = r.rules && !r.rules.passed;
  const steps = [
    r.heard && stepRow("heard", "Heard", `“${esc(r.heard)}”`),
    // the phone camera was on: what it showed (simulated shot) or that it was their own camera
    (r.seenAll?.length || r.seen) && stepRow("seen", "Seen", (r.seenAll?.length ? r.seenAll : [r.seen])
      .map(v => esc(v.shows || (v.source === "webcam" ? "Their phone camera was on" : v.what))).join("; then "),),
    stepRow("understood", "Understood", `${esc(r.action)}${r.fields?.length ? ` · ${r.fields.map(([k, v]) => `${esc(k)} ${esc(v)}`).join(", ")}` : ""}`),
    r.tool && stepRow("tool", "Tool call", `<code>${esc(r.tool.name)}</code>${argWords(r.tool.args) ? ` · ${esc(argWords(r.tool.args))}` : ""}`),
    ...r.lookup.map(l => stepRow("lookup", "Looked up", `${esc(l.system)}: ${esc(l.found)}`)),
    r.rules && (stopped ? stepRow("stop", r.rules.safety ? "Safety rule" : "Plant rule", `Refused: ${esc(r.rules.reason || r.rules.rule)}`, "stop")
      : stepRow("rule", "Plant rules", `${r.rules.checked ? `${r.rules.checked} checked, ` : ""}allowed${r.rules.needs_approval ? ", needs approval" : ""}`, "ok")),
    r.rules?.rules?.length && `<li class="rules"><span></span><b></b><details><summary>The ${r.rules.rules.length} rule${r.rules.rules.length === 1 ? "" : "s"} checked</summary><ul>${r.rules.rules.map(id => { const f = r.rules.fired?.find(x => x.id === id);
      return `<li data-fired="${f ? f.effect : ""}"><code>${esc(id)}</code>${f ? ` ${f.effect === "block" ? "refused" : f.effect === "require_approval" ? "needs approval" : "warned"}: ${esc(f.message)}` : " passed"}</li>`; }).join("")}</ul></details></li>`,
    r.readback && stepRow("readback", "Read back", esc(r.readback)),
    r.verdict && stepRow("approval", "Approver agent", `${esc(personName(s, r.verdict.speaker))} read the request and ${esc(r.verdict.did)} it${r.verdict.why ? `: “${esc(r.verdict.why)}”` : ""}`, r.verdict.did === "approved" ? "ok" : "stop"),
    r.pending && stepRow("approval", "Approval", r.decided ? `${esc(personName(s, r.decided.approver))} ${r.decided.approve ? "approved" : "rejected"} it${r.decided.waited_seconds != null ? ` after ${Math.max(1, Math.round(r.decided.waited_seconds / 60))} min` : ""}` : `Waiting for the ${esc(roleWords(r.pending.role))}`, r.decided ? (r.decided.approve ? "ok" : "stop") : "warn"),
    ...r.written.map(w => stepRow("written", w.system, esc(w.what), "ok")),
    ...r.erp.map(x => erpRow(x, r, s)),
    r.told.length && stepRow("told", "Told", [...new Set(r.told.flatMap(t => t.to.map(p => personName(s, p))))].map(esc).join(", ")),
  ].filter(Boolean).join("");
  return `<article class="chain" data-tone="${st.tone}"><header><small>${time(r.at)} · ${esc(personName(s, r.speaker))} · ${esc(r.id)}</small><span class="st" data-tone="${st.tone}">${esc(st.word)}</span></header><ol>${steps}</ol></article>`;
}
// one ERPNext report: the documents it wrote (each a link into ERPNext's desk), or ERPNext's reason for refusing
function erpDocLine(s, d, wait) {
  const st = wait || DOCSTATUS[d.docstatus] || DOCSTATUS[0];
  return `<li>${docLink(s, d)}<span class="st" data-tone="${st.tone}">${esc(st.word)}</span>${d.what ? `<small>${esc(d.what)}</small>` : ""}</li>`;
}
function erpRow(x, r, s) {
  const took = x.ms != null ? `<small>ERPNext took ${erpMs(x.ms)}</small>` : "";
  if (x.ok === false) return `<li class="erp" data-tone="stop"><span class="si">${icon("stop")}</span><div><p class="erp-h"><b>ERPNext refused</b>${took}</p>
    <p class="erp-why">${esc(x.error || "ERPNext gave no reason.")}</p><p class="erp-note">Audrey's plant record still stands; only the ERPNext copy is missing.</p></div></li>`;
  const docs = x.docs || [];
  if (!docs.length) return "";
  const waiting = x.status === "pending_approval" && !r.decided;
  const who = waiting && r.pending ? Object.values(s.people).find(p => p.role === r.pending.role) : null;
  const wait = waiting ? { word: `waiting in ERPNext for ${who ? who.name : `the ${roleWords(r.pending?.role)}`}`, tone: "warn" } : null;
  const head = x.status === "undone" ? "Reversed in ERPNext" : x.status === "pending_approval" ? (waiting ? "Held in ERPNext" : "Drafted in ERPNext") : "Written to ERPNext";
  return `<li class="erp" data-tone="${waiting ? "warn" : x.status === "undone" ? "" : "ok"}"><span class="si">${icon("doc")}</span><div><p class="erp-h"><b>${head}</b>${took}</p>
    <ul class="erp-docs">${docs.map(d => erpDocLine(s, d, wait)).join("")}</ul></div></li>`;
}
// a change someone made in ERPNext's desk: its own chain, then what Audrey did about it
function changeBlock(c, s) {
  const tone = c.ok ? "wait" : "stop", doc = c.doctype && c.name ? docLink(s, c) : "";
  const steps = [
    `<li class="erp" data-tone="wait"><span class="si">${icon("doc")}</span><div><p class="erp-h"><b>Changed in ERPNext</b>${c.by ? `<small>by ${esc(c.by)}</small>` : ""}</p>
      ${doc ? `<ul class="erp-docs"><li>${doc}</li></ul>` : ""}</div></li>`,
    ...c.errors.map(x => `<li class="erp" data-tone="stop"><span class="si">${icon("stop")}</span><div><p class="erp-h"><b>Audrey could not act on it</b></p><p class="erp-why">${esc(x.error)}</p></div></li>`),
    c.docs.length && `<li class="erp" data-tone="ok"><span class="si">${icon("doc")}</span><div><p class="erp-h"><b>Written to ERPNext</b></p><ul class="erp-docs">${c.docs.map(d => erpDocLine(s, d)).join("")}</ul></div></li>`,
    ...c.told.map(t => stepRow("told", "Told", `${(t.to || []).map(p => esc(personName(s, p))).join(", ")}${t.message ? `: “${esc(t.message)}”` : ""}`)),
  ].filter(Boolean).join("");
  return `<article class="chain from-erp" data-tone="${tone}"><header><small>${time(c.at)} · ${esc(changeTitle(c))}</small><span class="st" data-tone="${tone}">${c.ok ? "from ERPNext" : "not acted on"}</span></header><ol>${steps}</ol></article>`;
}
let shownChain = "";
function drawTimeline(s, sc) {
  const a = automated(s, sc);
  const blocks = [...a.rows.map(r => [r.at, chainBlock(r, s)]), ...a.changes.map(c => [c.at, changeBlock(c, s)]),
    ...a.first.map(u => [u.at, `<article class="chain first"><header><small>${time(u.at)} · Audrey spoke first</small><span class="st" data-tone="wait">unprompted</span></header>
      <ol>${stepRow("told", `To ${personName(s, u.speaker)}`, `“${esc(u.english || u.text)}”`, "wait")}</ol></article>`]),
    ...a.plain.filter(k => k.said).map(k => [k.at, `<article class="chain"><header><small>${time(k.at)} · Audrey → ${esc(personName(s, k.e.speaker))}</small><span class="st">no tool call</span></header>
      <ol>${k.heard ? stepRow("heard", "Heard", `“${esc(k.heard)}”`) : ""}${stepRow("tool", "Decided", esc(k.e.why))}${stepRow("readback", "Said", esc(k.said.english || k.said.text))}</ol></article>`]),
    ...a.asked.map(k => [k.at, `<article class="chain"><header><small>${time(k.at)} · ${esc(personName(s, k.speaker))} asked</small><span class="st">answered, nothing written</span></header>
      <ol>${k.heard ? stepRow("heard", "Heard", `“${esc(k.heard)}”`) : ""}${k.found.length ? k.found.map(f => stepRow("lookup", f.system, `${esc(f.found)}${f.url ? ` · <a href="${esc(f.url)}" target="_blank" rel="noopener">${esc(f.name)}</a>` : ""}`)).join("") : stepRow("lookup", "Looked up", `${esc(k.topic)}${k.ref ? `: ${esc(k.ref)}` : ""}`)}${k.answer ? stepRow("readback", "Answered", esc(k.answer.english || k.answer.text)) : ""}</ol></article>`])].sort((x, y) => (x[0] < y[0] ? 1 : -1)).map(x => x[1]).join("");
  const html = blocks || '<p class="empty">Nothing has happened in this area yet. Play a job above, or talk to Audrey in the Talk tab. Each request then shows here step by step: heard, understood, looked up, rule-checked, approved, written, told.</p>';
  if (html !== shownChain) { $("timeline").innerHTML = html; shownChain = html; }
  // the strip under the scene: what was done here without paper, a phone call or a screen
  const n = (k, one, many) => `<b>${k}</b> ${k === 1 ? one : many}`;
  $("auto").innerHTML = [
    ["clipboard", `${n(a.records.length, "record", "records")} written in ${n(a.systems.size, "system", "systems")}`, a.records.length ? "ok" : ""],
    ...(s.erp?.connected || a.erpDocs.length ? [["doc", `${n(a.erpDocs.length, "document", "documents")} in ERPNext`, a.erpDocs.length ? "ok" : ""]] : []),
    ["approve", `${n(a.approvals, "approval", "approvals")} routed`, a.approvals ? "ok" : ""],
    ["bell", `${n(a.told.size, "person", "people")} told`, a.told.size ? "ok" : ""],
    ["stop", `${n(a.stopped, "step", "steps")} stopped${a.safety ? ` (${a.safety} safety)` : ""}`, a.stopped ? "stop" : ""],
    ["wave", `Audrey spoke first ${n(a.first.length, "time", "times")}`, a.first.length ? "wait" : ""],
  ].map(([ic, text, tone]) => `<li data-tone="${tone}">${icon(ic)}<span>${text}</span></li>`).join("");
}

// --------------------------------------------------------------- Audrey: watching now, carried out
function watching(s, sc) {
  const P = s.plant, out = [], add = (text, tone = "", small = "") => out.push({ text, tone, small });
  for (const e of sc.pending) add(`Waiting for the ${roleWords(e.approver_role)} to decide`, "warn", `${e.id} · ${oneSentence(e.say)}`);
  for (const e of sc.entries.filter(x => x.status === "read_back")) add(`Read back to ${personName(s, e.speaker)}, waiting for their yes`, "wait", oneSentence(e.say));
  if (A.zone === "mould") for (const id of A.places) {
    const m = P.machines[id], permit = Object.values(P.lockout_permits).find(p => p.machine_id === id && p.status === "open");
    if (permit) add(`${m.name}: ${Object.keys(permit.locks).length} of ${m.lockout_list.length} locks on`, Object.keys(permit.locks).length < m.lockout_list.length ? "warn" : "ok", "No restart until every lock is off and the supervisor agrees");
    else add(`${m.name} is ${m.status}`, { running: "ok", down: "stop" }[m.status] || "wait");
    const order = Object.entries(P.orders).find(([, o]) => o.machine_id === id && o.qty_left > 0);
    if (order) add(`Order ${order[0]} on ${m.name}: ${order[1].qty_left} left, due ${order[1].due}`, "wait");
  }
  if (A.zone === "pumps") { const r = P.inspection_rounds["R-1"], open = Object.values(P.work_orders).filter(w => w.status === "open" && here.has(w.machine_id));
    add(`Inspection round: ${r.done.length} of ${r.machines.length} pumps read`, r.done.length === r.machines.length ? "ok" : "wait", r.done.length < r.machines.length ? `Still to read: ${r.machines.filter(m => !r.done.includes(m)).join(", ")}` : "");
    for (const w of open) add(`Work order open on ${placeName(s, w.machine_id)}`, "stop", w.problem || ""); }
  if (A.zone === "tank") { const ep = Object.values(P.entry_permits).find(p => p.status === "open");
    add(ep ? `${personName(s, ep.entrant)} is inside Tank 2` : "Nobody is inside Tank 2", ep ? "warn" : "ok", ep ? "Checking in with them until they are out" : "Entry needs a gas test and the safety officer"); }
  if (A.zone === "dock") { const n = Object.keys(P.goods_receipts).length, all = Object.keys(s.reference.invoices).length, picks = Object.values(P.picks).filter(p => p.status === "open").length;
    add(`${n} of ${all} expected deliveries received`, n === all ? "ok" : "wait"); if (picks) add(`${picks} pick on its way from stores`, "wait"); }
  if (A.zone === "line2") for (const id of A.places) { const st = P.line_stock[id]; if (!st) continue; const [item, v] = Object.entries(st.items)[0];
    add(`${st.name}: ${v.qty} ${item}`, v.qty < v.min ? "stop" : "ok", v.qty < v.min ? `Below the refill level of ${v.min}` : `Refill level ${v.min}`); }
  if (A.zone === "office") { const booked = Object.keys(P.sales_orders || {}).length;
    add(`${booked} sales order${booked === 1 ? "" : "s"} booked here`, booked ? "ok" : "", "Each one is a Sales Order in ERPNext"); }
  if (A.zone === "bike") { const sts = bikeStations(s), missed = sts.filter(x => x.status === "missed");
    add(`${sts.filter(x => x.serial).length} of ${sts.length} stations have a bike`, "wait");
    for (const x of missed) add(`${x.name}: a step was missed`, "stop", x.bike?.held ? `Bike ${x.serial} held: ${x.bike.held.reason}` : ""); }
  return out;
}
function carried(s, sc) {
  const out = [], docs = erpDocs(s, new Set(sc.entries.map(e => e.id)));
  for (const e of [...sc.entries].reverse()) {
    if (e.status === "committed") out.push({ text: oneSentence(e.say), tone: "ok", small: `${time(e.committed_at || e.created_at)} · saved for ${personName(s, e.speaker)}${e.approver ? ` · approved by ${personName(s, e.approver)}` : ""}` });
    else if (e.status === "blocked") out.push({ text: oneSentence(e.say), tone: "stop", small: `${time(e.created_at)} · ${e.safety_stop ? "safety stop" : "refused"} for ${personName(s, e.speaker)}` });
    else if (e.status === "rejected") out.push({ text: oneSentence(e.say), tone: "stop", small: `${time(e.created_at)} · rejected${e.approver ? ` by ${personName(s, e.approver)}` : ""}` });
    else continue;
    out[out.length - 1].docs = docs.filter(d => d.entry_id === e.id);
  }
  return out;
}
function drawBrief(s, sc) {
  const fill = (ul, items, none) => { ul.textContent = "";
    for (const it of items) { const li = el("li"); li.dataset.tone = it.tone; li.append(el("span", "", it.text)); if (it.small) li.append(el("small", "", it.small));
      if (it.docs?.length) { const d = el("span", "erp-links"); d.innerHTML = it.docs.map(x => `${docLink(s, x)}${x.docstatus === 2 ? " <small>cancelled</small>" : x.docstatus === 0 ? " <small>draft</small>" : ""}`).join(""); li.append(d); }
      ul.append(li); }
    if (!items.length) ul.append(el("li", "empty muted", none)); };
  const w = watching(s, sc), d = carried(s, sc);
  fill($("watching"), w, "Nothing needs watching here right now."); fill($("done"), d.slice(0, 12), "Nothing yet in this area. Every entry Audrey saves or refuses is listed here.");
  const v = voiceState(s, new Set([...sc.floor, ...sc.call])), word = v ? `${cap(v.state)} · ${personName(s, v.who)}` : "Idle";
  $("brief-voice").textContent = word; $("brief-voice").dataset.tone = v && v.state !== "waiting" ? "wait" : "";
  $("fab").dataset.voice = v?.state || "";
  const n = w.filter(x => x.tone === "warn" || x.tone === "stop").length;
  $("fab-n").hidden = !n; $("fab-n").textContent = n;
  $("fab").setAttribute("aria-label", `Audrey: ${n ? `${n} thing${n === 1 ? " needs" : "s need"} attention in this area. ` : ""}What she has done and is watching here.`);
}
const cap = t => (t ? t.charAt(0).toUpperCase() + t.slice(1) : t);

// --------------------------------------------------------------- the header's area links show what is waiting in each
function drawAreas(s) {
  for (const a of AREAS) {
    const link = document.querySelector(`body > header nav a[href="/twin/${a.id}"]`); if (!link) continue;
    const n = areaScope(s, a).pending.length; link.querySelector(".n")?.remove();
    if (n) { const b = el("span", "n", String(n)); b.setAttribute("aria-label", `${n} waiting for approval`); link.append(b); }
  }
}

// --------------------------------------------------------------- talk: the headset, in the page
let ws = null, micCtx, playCtx, playAt = 0, sources = [], talking = false, lastRow = {}, badgeSet = false;
function say(cls, who, text) {
  const log = $("talk"); log.querySelector(".empty")?.remove();
  const row = el("div", `row ${cls}`), body = el("div", "", text); row.append(el("small", "", who), body); log.prepend(row); return body;
}
function playPcm(buf) {                        // 24 kHz PCM16 from Gemini
  const pcm = new Int16Array(buf), f32 = new Float32Array(pcm.length);
  for (let i = 0; i < pcm.length; i++) f32[i] = pcm[i] / 32768;
  const ab = playCtx.createBuffer(1, f32.length, 24000); ab.copyToChannel(f32, 0);
  const src = playCtx.createBufferSource(); src.buffer = ab; src.connect(playCtx.destination);
  playAt = Math.max(playAt, playCtx.currentTime + 0.05); src.start(playAt); playAt += ab.duration;
  sources.push(src); src.onended = () => (sources = sources.filter(x => x !== src));
}
const hush = () => { sources.forEach(s => { try { s.stop(); } catch {} }); sources = []; playAt = 0; };
const WORKLET = `registerProcessor("pcm", class extends AudioWorkletProcessor {
  process(inputs) { const c = inputs[0][0]; if (c) { const o = new Int16Array(c.length);
    for (let i = 0; i < c.length; i++) o[i] = Math.max(-1, Math.min(1, c[i])) * 32767;
    this.port.postMessage(o.buffer, [o.buffer]); } return true; } });`;
const voiceWord = (text, tone = "") => { $("voice").textContent = text; $("voice").dataset.tone = tone; };
const talkReady = on => { for (const b of [$("ptt"), $("text"), $("typed").querySelector("button")]) b.disabled = !on; };
$("connect").onclick = async () => {
  if (ws) { ws.close(); return; }
  let mic = true;
  try {
    const stream = await navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true } });
    micCtx = new AudioContext({ sampleRate: 16000 });
    await micCtx.audioWorklet.addModule(URL.createObjectURL(new Blob([WORKLET], { type: "text/javascript" })));
    const node = new AudioWorkletNode(micCtx, "pcm");
    micCtx.createMediaStreamSource(stream).connect(node);
    node.port.onmessage = e => { if (talking && ws?.readyState === 1) ws.send(e.data); };
  } catch { mic = false; }                      // no microphone: typing still works
  playCtx = new AudioContext({ sampleRate: 24000 });
  ws = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/ws/voice?badge=${encodeURIComponent($("badge").value)}`);
  ws.binaryType = "arraybuffer"; voiceWord("Connecting…", "wait");
  ws.onmessage = e => {
    if (e.data instanceof ArrayBuffer) return playPcm(e.data);
    const m = JSON.parse(e.data);
    if (m.type === "ready") { voiceWord(m.live ? `Connected${mic ? "" : " · no microphone, type instead"}` : m.message, m.live ? "ok" : "warn"); talkReady(m.live); $("ptt").disabled = !m.live || !mic; $("connect").textContent = "Disconnect"; camAnnounce(); camStatus(); }
    else if (m.type === "transcript") { const k = m.who; if (!lastRow[k]) lastRow[k] = say(k, k === "worker" ? "You" : "Audrey", ""); lastRow[k].textContent += m.text; }
    else if (m.type === "turn_complete") lastRow = {};
    else if (m.type === "interrupted") hush();
    else if (m.type === "tool") say(m.result.status || "ok", `${m.name.replaceAll("_", " ")} · ${decision(m.result.status).word}`, m.result.say || "");
    else if (m.type === "notice") say("notify", "Plant notice", m.message);
    else if (m.type === "error") say("error", "Voice stopped", m.message);
  };
  ws.onclose = () => { ws = null; micCtx?.close(); playCtx?.close(); micCtx = playCtx = null; talkReady(false); $("connect").textContent = "Connect headset"; if (state?.live) voiceWord("Not connected"); };
};
function ptt(down) {
  if (!ws || ws.readyState !== 1 || talking === down || $("ptt").disabled) return;
  talking = down; if (down) hush();
  $("ptt").classList.toggle("primary", down); $("ptt").textContent = down ? "Listening…" : "Hold to talk";
  ws.send(JSON.stringify({ type: "ptt", down }));
}
$("ptt").onpointerdown = e => { e.preventDefault(); ptt(true); };
$("ptt").onpointerup = $("ptt").onpointerleave = () => ptt(false);
$("ptt").onkeydown = e => { if ((e.code === "Space" || e.code === "Enter") && !e.repeat) { e.preventDefault(); ptt(true); } };
$("ptt").onkeyup = e => { if (e.code === "Space" || e.code === "Enter") ptt(false); };
$("typed").onsubmit = e => { e.preventDefault(); const t = $("text").value.trim(); if (!t || !ws) return; say("worker", "You (typed)", t); ws.send(JSON.stringify({ type: "text", text: t })); $("text").value = ""; };
$("badge").onchange = () => { ws?.close(); $("talk").textContent = ""; };
// ------------------------------------------------------------------ camera
// Off, a simulated phone camera (pictures of this area from /api/camera) or this computer's webcam. While the headset
// is connected and the camera is on, about one frame a second goes to Audrey (live.py passes it to Gemini Live), and the
// gateway records what the camera shows so the Timeline can say what Audrey saw.
const cam = { mode: "off", shot: null, stream: null }, camCanvas = document.createElement("canvas");
let SHOTS = [];
fetch(`/api/camera?area=${encodeURIComponent(A.id)}`).then(r => r.json()).then(d => { SHOTS = d.shots || []; drawShots(); }).catch(() => drawShots());
function drawShots() {
  $("cam-mode").querySelector('[data-cam="sim"]').disabled = !SHOTS.length;
  $("cam-shots").replaceChildren(...SHOTS.map(s => {
    const b = el("button", "cam-shot"), img = el("img"); b.type = "button"; b.setAttribute("aria-pressed", String(cam.shot === s.id));
    b.title = s.shows; img.src = s.url; img.alt = ""; b.append(img, el("span", "", s.title)); b.onclick = () => setCam("sim", s.id); return b;
  }));
}
const camAnnounce = () => { if (ws?.readyState === 1) ws.send(JSON.stringify({ type: "camera", source: cam.mode, shot: cam.mode === "sim" ? cam.shot : null })); };
async function setCam(mode, shot) {
  if (mode === "webcam" && !cam.stream) {
    try { cam.stream = await navigator.mediaDevices.getUserMedia({ video: { width: { ideal: 1280 }, facingMode: "environment" } }); }
    catch { $("cam-note").textContent = "No camera here, or permission was refused. The simulated camera still works."; mode = "off"; }
  }
  if (mode !== "webcam" && cam.stream) { cam.stream.getTracks().forEach(t => t.stop()); cam.stream = null; }
  cam.mode = mode; cam.shot = mode === "sim" ? (shot || cam.shot || SHOTS[0]?.id || null) : null;
  for (const b of $("cam-mode").querySelectorAll("button")) b.setAttribute("aria-pressed", String(b.dataset.cam === mode));
  $("cam-shots").hidden = mode !== "sim"; drawShots();
  const v = $("cam-video"), img = $("cam-img"), s = SHOTS.find(x => x.id === cam.shot);
  $("cam-view").hidden = mode === "off"; v.hidden = mode !== "webcam"; img.hidden = mode !== "sim";
  if (mode === "webcam") { v.srcObject = cam.stream; v.play().catch(() => {}); } else v.srcObject = null;
  if (s) { img.src = s.url; img.alt = s.shows; }
  $("cam-cap").textContent = mode === "sim" ? (s?.title || "") : mode === "webcam" ? "This computer's camera" : "";
  camAnnounce(); camStatus();
}
function camStatus() {
  const on = cam.mode !== "off", live = ws?.readyState === 1;
  $("cam-st").textContent = !on ? "" : live ? "Audrey sees this" : "Connect the headset to show Audrey";
  $("cam-st").dataset.tone = live ? "ok" : "wait";
}
function sendFrame() {
  camStatus();
  if (cam.mode === "off" || ws?.readyState !== 1) return;
  const src = cam.mode === "webcam" ? $("cam-video") : $("cam-img");
  const w = cam.mode === "webcam" ? src.videoWidth : src.naturalWidth, h = cam.mode === "webcam" ? src.videoHeight : src.naturalHeight;
  if (!w || !h) return;
  const k = Math.min(1, 768 / w); camCanvas.width = Math.round(w * k); camCanvas.height = Math.round(h * k);
  camCanvas.getContext("2d").drawImage(src, 0, 0, camCanvas.width, camCanvas.height);
  ws.send(JSON.stringify({ type: "frame", data: camCanvas.toDataURL("image/jpeg", .72).split(",")[1] }));
}
setInterval(sendFrame, 1000);
for (const b of $("cam-mode").querySelectorAll("button")) b.onclick = () => setCam(b.dataset.cam);

// the mic on the scene: the same headset as the Talk tab, where it cannot be missed
const micLabel = text => { const b = $("mic"); b.lastChild.textContent = text; };
$("mic").onclick = () => { if (!ws) { showTab("talk"); $("connect").click(); } };
$("mic").onpointerdown = e => { if (ws) { e.preventDefault(); ptt(true); } };
$("mic").onpointerup = $("mic").onpointerleave = () => ptt(false);
$("mic").onkeydown = e => { if (ws && (e.code === "Space" || e.code === "Enter") && !e.repeat) { e.preventDefault(); ptt(true); } };
$("mic").onkeyup = e => { if (e.code === "Space" || e.code === "Enter") ptt(false); };
// what a worker here is showing Audrey on their phone camera (a `camera` event: a recorded job's {camera} step, or the
// live Talk tab), as a picture in the corner of the scene, so the audience sees what Audrey saw
function drawCamPip(s, sc) {
  const here = new Set(sc.floor);
  const last = [...s.events].reverse().find(e => e.type === "camera" && here.has(e.speaker));
  const shot = last && last.source === "sim" ? SHOTS.find(x => x.id === last.shot) : null;
  const pip = $("cam-pip");
  pip.hidden = !last || last.source === "off" || (last.source === "sim" && !shot);
  if (pip.hidden) return;
  const img = pip.querySelector("img"), url = shot ? shot.url : "";
  img.hidden = !shot; if (shot && img.getAttribute("src") !== url) { img.src = url; img.alt = shot.shows; }
  pip.querySelector("b").textContent = `${personName(s, last.speaker)}'s phone camera`;
  pip.querySelector("span").textContent = shot ? shot.title : "On: Audrey sees what it shows";
}
function drawMic(s) {
  $("mic").disabled = !s.live; $("mic").classList.toggle("down", talking);
  micLabel(!s.live ? "Voice is off" : !ws ? "Talk to Audrey" : talking ? "Listening…" : $("ptt").disabled ? "Type in the Talk tab" : "Hold to talk");
  const me = $("badge").value, lat = [...s.events].reverse().find(e => e.type === "latency" && e.speaker === me);
  $("mic-note").textContent = !s.live ? "No Gemini key on this server" : ws && lat ? `Audrey answered in ${(lat.first_audio_ms / 1000).toFixed(1)} s` : ws ? `Speaking as ${personName(s, me)}` : "";
  $("mic-note").dataset.tone = ws && lat ? "ok" : "";
}
function drawTalk(s, sc) {
  if (!badgeSet) {
    const first = [...sc.floor, ...Object.keys(s.people).filter(id => !sc.floor.includes(id))];
    for (const id of first) $("badge").add(new Option(`${s.people[id].name} · ${roleWords(s.people[id].role)}${sc.floor.includes(id) ? " · here" : ""}`, id));
    badgeSet = true;
  }
  if (!s.live) { $("connect").disabled = true; if (!ws) { voiceWord("Voice is off on this server: no Gemini key is set.", "warn");
    if (!$("talk").querySelector(".off")) $("talk").replaceChildren(el("p", "empty off", "Add GEMINI_API_KEY to Audrey/.env and restart the server to talk to Audrey here. The recorded jobs above still play without it.")); } }
  else $("connect").disabled = false;
}

// --------------------------------------------------------------- the recorded voices of a scenario
// Each line the runner plays carries its recording (made by scripts/make_replay.py); they play in order as they arrive.
let heard = null, soundOn = true, queue = [], speaking = null;
const player = new Audio();
player.onended = player.onerror = () => { speaking = null; next(); };
function next() { if (speaking || !soundOn) return; const url = queue.shift(); if (!url) return; speaking = url; player.src = url; player.play().catch(() => { speaking = null; }); }
function voices(s) {
  const last = s.events.length ? s.events[s.events.length - 1].seq : 0;
  if (heard === null || last < heard) { heard = last; queue = []; return; }      // only what happens from now on; a reset starts over
  for (const e of s.events) if (e.seq > heard && e.audio && (e.type === "utterance" || e.type === "speech")) queue.push(e.audio);
  heard = last; next();
}
$("sound").onclick = () => { soundOn = !soundOn; $("sound").setAttribute("aria-pressed", soundOn); $("sound").textContent = soundOn ? "Sound on" : "Sound off"; if (!soundOn) { player.pause(); queue = []; speaking = null; } };

// --------------------------------------------------------------- live
function draw(s) {
  state = s; const sc = scope(s); voices(s);
  $("meta").textContent = `Plant · live · policy ${s.policy_version}`;
  cast.clear(); for (const id of sc.call) cast.add(id);
  if (scene) { scene.update(s); const v = voiceState(s, new Set(sc.floor)); scene.setAudrey(v?.who || null, v?.state === "speaking"); }
  panel.draw(s, $("p-area")); drawAreas(s); drawRunner(s); drawPeople(s, sc); drawApprovals(s, sc); drawTimeline(s, sc); drawBrief(s, sc); drawTalk(s, sc); drawMic(s); drawCamPip(s, sc);
}
const refresh = live(draw);
