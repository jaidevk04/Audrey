// /overview: the plant's areas as live cards (each opens that area's page), the session's totals, the evaluation
// checks, the people on shift and the approvals waiting. Everything comes from /api/state and /ws/events.
import { $, el, icon, live, activity, personName, roleWords, oneSentence, decision, bikeStations, STATION_TONE, erpDocs, erpHost, docLink } from "./common.js";
import { PLANT_AREAS, areaScope } from "./floor-layout.js";

let DOC = null;

// one area: what is happening there now, who is there, and the jobs that can be played on its page
function card(state, area, lead) {
  const sc = areaScope(state, area), jobs = DOC.stories.filter(s => s.area === area.id && s.group !== "demo"), last = sc.entries[sc.entries.length - 1];
  const playing = state.runner.status === "playing" && jobs.some(s => s.id === state.runner.story);
  const st = sc.pending.length ? { word: `${sc.pending.length} waiting for approval`, tone: "warn" } : last?.status === "blocked" ? { word: "stopped by Audrey", tone: "stop" }
    : playing ? { word: "job playing", tone: "wait" } : sc.entries.length ? { word: "working", tone: "ok" } : { word: "quiet", tone: "" };
  const a = el("a", "scard" + (lead ? " lead" : "")); a.href = `/twin/${area.id}`; a.dataset.tone = st.tone === "ok" ? "" : st.tone;
  const top = el("div", "top"), h = el("h3", "", area.name); h.style.cssText = `margin:0;font-weight:650;font-size:${lead ? "1.25rem" : "1.0625rem"};line-height:1.3;letter-spacing:-.005em`;
  const s = el("span", "st", st.word); s.dataset.tone = st.tone;
  const left = el("div", "ttl"), tile = el("span", "tile"); tile.innerHTML = icon(area.icon); left.append(tile, h); top.append(left, s); a.append(top);
  a.append(el("p", "proves", area.sub));
  if (area.zone === "bike") {
    const ul = el("ul", "strip"); ul.setAttribute("aria-label", "Line 1 stations");
    for (const stn of bikeStations(state)) {
      const li = el("li"); li.dataset.tone = STATION_TONE[stn.status];
      const t = el("span", "st", stn.status); t.dataset.tone = STATION_TONE[stn.status];
      li.append(el("b", "", stn.name), el("span", "", stn.serial ? `Bike ${stn.serial}` : "no bike"), t);
      ul.append(li);
    }
    a.append(ul);
  }
  const u = [...state.events].reverse().find(e => e.type === "utterance" && sc.floor.includes(e.speaker));
  if (u) { const p = el("p", "said"); p.append(el("b", "", (u.who === "audrey" ? `Audrey → ${personName(state, u.speaker)}` : personName(state, u.speaker)) + ": "), document.createTextNode("“" + u.text + "”")); a.append(p); }
  const who = el("p", "who"); who.innerHTML = icon("users"); who.append(sc.floor.length ? sc.floor.map(id => personName(state, id)).join(", ") : "Nobody here right now"); a.append(who);
  if (jobs.length) { const ul = el("ul", "jobs"); ul.setAttribute("aria-label", "Jobs you can play on this page"); ul.append(...jobs.map(j => { const li = el("li"); li.innerHTML = icon("play"); li.append(j.title); return li; })); a.append(ul); }
  const open = el("span", "open"); open.innerHTML = `${icon("arrow")} Open ${area.name}`;
  const foot = el("div", "foot"); foot.append(open);
  // how many ERPNext documents this area's entries wrote this session (a line, not a tile)
  if (state.erp?.connected || state.erp?.url) {
    const k = erpDocs(state, new Set(sc.entries.map(e => e.id))).length, n = el("span", "erp-n");
    n.innerHTML = icon("doc"); n.append(k ? `${k} ERPNext document${k === 1 ? "" : "s"} this session` : "No ERPNext documents yet");
    if (!k) n.dataset.none = ""; foot.append(n);
  }
  a.append(foot);
  return a;
}

function render(state) {
  if (!DOC) return;
  $("meta").textContent = state.live ? `voice on · ${state.connected.length} microphone${state.connected.length === 1 ? "" : "s"} connected` : "voice off · replay still plays";
  // the session as one line of words with the numbers in bold (not tiles)
  const t = state.session, part = (k, one, many) => { const s = el("span"); s.append(el("b", "", String(k)), ` ${k === 1 ? one : many}`); return s; };
  $("totals").replaceChildren(...(t.sentences
    ? [part(t.sentences, "sentence spoken", "sentences spoken"), part(t.records, "record written", "records written"),
       part(t.approvals, "approval given", "approvals given"), part(t.unsafe_stopped, "unsafe action stopped", "unsafe actions stopped")]
    : [el("span", "none", "Nothing has happened yet this session. Play a job, or talk to Audrey on an area page.")]));
  drawErp(state);
  drawRecap(state);
  $("areas").replaceChildren(...PLANT_AREAS.map(a => card(state, a, false)));

  const passed = state.checks.filter(c => c.passed).length;
  $("checksLine").textContent = `${passed} of ${state.checks.length} pass, played through the plant rules when the server started.`;
  $("checks").replaceChildren(...state.checks.map(c => { const li = el("li"); const s = el("span", "st", c.passed ? "passes" : "fails"); s.dataset.tone = c.passed ? "ok" : "stop"; li.append(el("span", "", c.title), s); return li; }));

  const R = state.reliability; $("rel").hidden = !R;
  if (R) $("rel").innerHTML = `Unscripted agents, ${R.runs_each} runs of each of ${R.scenarios.length} jobs: the slip was caught in <b>${R.caught} of ${R.total_with_slip}</b> runs and the job was finished in <b>${R.finished} of ${R.total}</b>.`;
  const said = state.events.filter(e => e.type === "utterance").slice(-6).reverse();
  $("said").replaceChildren(...(said.length ? said.map(u => {
    const li = el("li", "said-row"), sm = el("small"); sm.innerHTML = icon(u.who === "audrey" ? "wave" : "speech"); sm.append(u.who === "audrey" ? `Audrey → ${personName(state, u.speaker)}` : personName(state, u.speaker));
    li.dataset.who = u.who; li.append(sm, el("span", "", u.text)); return li;
  }) : [el("li", "empty", "Nobody has spoken yet.")]));
  const waiting = state.entries.filter(e => e.status === "pending_approval");
  $("waitingN").textContent = waiting.length ? String(waiting.length) : "";
  $("waiting").replaceChildren(...(waiting.length ? waiting.map(e => {
    const who = Object.values(state.people).find(p => p.role === e.approver_role);
    const li = el("li"); li.append(el("small", "", `For ${who ? who.name : roleWords(e.approver_role)} · ${roleWords(e.approver_role)}`), el("span", "", oneSentence(e.say)));
    return li;
  }) : [el("li", "empty", "Nothing is waiting.")]));
  const rows = Object.keys(state.people).map(id => ({ id, a: activity(state, id) })).sort((x, y) => (y.a.tone ? 1 : 0) - (x.a.tone ? 1 : 0));
  $("people").replaceChildren(...rows.map(({ id, a }) => {
    const p = state.people[id], li = el("li");
    const s = el("span", "st", a.tone ? decision({ ok: "committed", stop: "blocked", warn: "pending_approval", wait: "read_back" }[a.tone]).word : ""); s.dataset.tone = a.tone;
    li.append(el("b", "", p.name), a.tone ? s : el("span"), el("small", "", `${roleWords(p.role)} · ${a.text}`));
    return li;
  }));
}

const WATCHED = { Bin: "stock levels", "Purchase Receipt": "receipts", "Material Request": "material requests", "Sales Order": "sales orders" };
// the link to the real ERPNext: who Audrey is signed in as and where, or why it is not connected
function drawErp(state) {
  const E = state.erp || {}, p = $("erp"), all = state.session?.erp_docs ?? erpDocs(state, new Set(state.entries.map(e => e.id))).length;
  const st = el("span", "st", E.connected ? "ERPNext connected" : E.url ? "ERPNext not connected" : "ERPNext link off");
  st.dataset.tone = E.connected ? "ok" : E.url ? "stop" : "";
  const parts = E.connected ? [`as ${E.user} at ${erpHost(E.url)}`, `${all} document${all === 1 ? "" : "s"} written this session`,
    ...(E.watching?.length ? [`watching ${E.watching.map(d => WATCHED[d] || d).join(", ")} for changes people make there`] : [])]
    : [E.error || "Audrey's plant records are kept, but nothing is copied to ERPNext."];
  if (E.connected && E.error) parts.push(`last refusal: ${E.error.length > 120 ? `${E.error.slice(0, 117)}…` : E.error}`);
  p.replaceChildren(st, ...parts.map(t => el("span", "", t)));
}

// ---------------------------------------------------------------- the full demo
// "Play the full demo": a fresh session (so the recap is this run's alone), then chapter 1 on its area page.
// At the end the last chapter opens /overview?demo=done: each chapter, what it showed, and the ERPNext documents it wrote.
$("play-demo").onclick = async () => {
  $("play-demo").disabled = true;
  await fetch("/api/demo/start", { method: "POST" });
  const first = DOC?.demo && DOC.stories.find(s => s.id === DOC.demo.chapters[0].story);
  location.href = first ? `/twin/${first.area}?demo=1` : "/overview";
};
const showRecap = new URLSearchParams(location.search).get("demo") === "done";
function drawRecap(state) {
  const box = $("recap"), D = DOC?.demo;
  box.hidden = !showRecap || !D; if (box.hidden) return;
  const t = state.session, areas = Object.fromEntries(PLANT_AREAS.map(a => [a.id, a.name]));
  const docsOf = id => {          // the latest state of each document this chapter wrote
    const m = new Map();
    for (const e of state.erp_log || []) if (e.story === id) for (const d of e.docs || []) m.set(`${d.doctype}|${d.name}`, d);
    return [...m.values()];
  };
  const rows = D.chapters.map((c, i) => {
    const st = DOC.stories.find(s => s.id === c.story), docs = docsOf(c.story);
    const note = c.erp_note ? `<li class="none">${esc(c.erp_note)}</li>` : "";
    return `<li><span class="n" ${docs.length || c.erp_note ? "" : "data-none"}>${i + 1}</span>
      <div class="t"><b>${esc(st.title)}</b><small>${esc(areas[st.area] || st.area)}</small></div>
      <ul class="shows">${(c.shows || []).map(x => `<li>${icon("check")}${esc(x)}</li>`).join("")}</ul>
      <ul class="docs">${note}${docs.map(d => `<li>${docLink(state, d)}</li>`).join("")}${!docs.length && !note ? `<li class="none">No ERPNext document: is the link to ERPNext on?</li>` : ""}</ul></li>`;
  }).join("");
  const html = `<header><h3>${esc(D.title)}: what the morning did</h3>
      <p>${t.sentences} sentences spoken in three languages, ${t.records} records written, ${t.approvals} approvals by named people, ${t.unsafe_stopped} unsafe actions stopped, ${t.camera} pictures read off a camera, and ${t.erp_docs} ERPNext documents written. Every document below opens in ERPNext.</p></header>
    <ol>${rows}</ol>`;
  if (box.dataset.html !== html) { box.dataset.html = html; box.innerHTML = html; }
}
const esc = s => String(s ?? "").replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

document.documentElement.style.setProperty("--hh", `${document.querySelector("header").offsetHeight}px`);
$("reset").onclick = async () => { $("reset").disabled = true; await fetch("/api/reset", { method: "POST" }); $("reset").disabled = false; };
fetch("/api/stories").then(r => r.json()).then(d => { DOC = d; live(render); });
