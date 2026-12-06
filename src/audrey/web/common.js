// Shared by /overview and the plant area pages: live state from the server, and plain words for what it means.
// Nothing here invents a status: every value shown is read from /api/state or /ws/events.

export const $ = id => document.getElementById(id);
export const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };
export const cap = s => (s ? s.charAt(0).toUpperCase() + s.slice(1) : s);

// rule outcomes, in the four status words the whole product uses
export const DECISION = {
  committed: { word: "saved", tone: "ok" }, blocked: { word: "refused", tone: "stop" }, rejected: { word: "rejected", tone: "stop" },
  pending_approval: { word: "waiting for approval", tone: "warn" }, read_back: { word: "read back", tone: "wait" },
  expired: { word: "expired", tone: "stop" }, undone: { word: "undone", tone: "" }, superseded: { word: "corrected", tone: "" },
  cancelled: { word: "cancelled", tone: "" }, invalid: { word: "needs more info", tone: "wait" },
};
export const decision = st => DECISION[st] || { word: (st || "").replaceAll("_", " "), tone: "" };

const SYSTEM = { MES: "Production system", CMMS: "Maintenance system", ERP: "Business system", EHS: "Safety system",
  QMS: "Quality system", Stores: "Stores", WMS: "Warehouse system", "Warranty portal": "Warranty portal" };
const THING = { bikes: "bike", holds: "hold", work_orders: "work order", lockout_permits: "lockout permit", entry_permits: "entry permit",
  goods_receipts: "goods receipt", discrepancy_notes: "shortage note", stock: "stock of", readings: "reading", inspection_rounds: "round",
  warranty_claims: "warranty claim", service_visits: "service visit", reservations: "reservation", line_stock: "line stock at",
  picks: "pick", orders: "order", reviews: "review", bike_readings: "reading", machines: "" };
const PLACE = { "L1-S1": "Frame and fork", "L1-S2": "Wheels", "L1-S3": "Brakes", "L1-S4": "Chain and gears", "L1-S5": "Final check",
  "ST-3": "Station 3", "ST-5": "Station 5", "TANK-2": "Effluent Tank 2", "DOCK-1": "Dock 1", "PUMP-HOUSE": "Pump house", STORES: "Stores",
  "SALES-DESK": "Sales desk", "MD-DESK": "MD's desk" };

// "Production system · record step · bike 1041"
export function recordLine(r, state) {
  const sys = SYSTEM[r.system] || r.system;
  let what = THING[r.table] ?? r.table.replaceAll("_", " ");
  let key = r.key;
  if (r.table === "machines") key = state.plant.machines[r.key]?.name || r.key;
  if (r.table === "line_stock") key = state.plant.line_stock[r.key]?.name || r.key;
  if (r.table === "picks" || r.table === "readings" || r.table === "bike_readings" || r.table === "reservations") key = "";
  const obj = [what, key].filter(Boolean).join(" ");
  return { system: sys, action: cap(r.action), object: obj };
}

export const personName = (state, id) => state.people[id]?.name || id;
export const roleWords = role => (role || "").replaceAll("_", " ");
export function placeName(state, id) {
  return state.plant.machines[id]?.name || state.plant.line_stock[id]?.name || state.bike_line?.stations?.[id]?.name || PLACE[id] || id;
}

// first sentence, without a leading "Stop." (the tone already says it)
export function oneSentence(text) {
  const t = (text || "").replace(/^Stop\.\s*/, "");
  const m = t.match(/^.*?[.?!](\s|$)/);
  return (m ? m[0] : t).trim();
}

// ------------------------------------------------------------------ scenarios
// Which people and which actions belong to a scenario, read from its steps.
export function cast(story) {
  const people = new Set(), kinds = new Set();
  for (const s of story.steps) {
    if (s.who) people.add(s.who);
    if (s.approve) people.add(s.approve);
    if (s.tool) kinds.add(s.tool);
  }
  return { people, kinds, speakers: new Set(story.steps.filter(s => s.who).map(s => s.who)) };
}

export function scenarioEntries(state, story) {
  const c = cast(story);
  return state.entries.filter(e => c.speakers.has(e.speaker) && c.kinds.has(e.kind));
}

// not started / ready / running / paused / waiting for a person / blocked / done / live
export function scenarioStatus(state, story) {
  const r = state.runner, mine = r.story === story.id;
  const entries = scenarioEntries(state, story);
  const last = entries[entries.length - 1];
  const waiting = entries.some(e => e.status === "pending_approval");
  const blocked = last && last.status === "blocked";
  if (mine) {
    if (r.status === "done") return { word: "done", tone: "ok" };
    if (waiting) return { word: "waiting for a person", tone: "warn" };
    if (blocked) return { word: "blocked", tone: "stop" };
    if (r.status === "playing") return { word: "running", tone: "wait" };
    return r.step > 0 ? { word: "paused", tone: "" } : { word: "ready", tone: "" };
  }
  if (!r.story && entries.length) {  // nobody is playing a story: this is someone speaking into a headset
    if (waiting) return { word: "waiting for a person", tone: "warn" };
    if (blocked) return { word: "blocked", tone: "stop" };
    return { word: "running live", tone: "wait" };
  }
  if (r.history[story.id] === "done") return { word: "done", tone: "ok" };
  return { word: "not started", tone: "" };
}

// what a person is doing, from their latest entry or an approval waiting for them
export function activity(state, id) {
  const p = state.people[id];
  const asked = state.entries.find(e => e.status === "pending_approval" && e.approver_role === p.role);
  if (asked) return { text: `Asked to approve: ${oneSentence(asked.say).replace(/\.$/, "")} (from ${personName(state, asked.speaker)})`, tone: "warn" };
  const mine = state.entries.filter(e => e.speaker === id);
  const last = mine[mine.length - 1];
  if (last) return { text: oneSentence(last.say), tone: decision(last.status).tone };
  return { text: p.station ? `At ${placeName(state, p.station)}` : "Available by phone", tone: "" };
}

export function voiceState(state, people) {
  const ev = [...state.events].reverse().find(e => e.type === "voice" && people.has(e.speaker));
  return ev ? { who: ev.speaker, state: ev.state } : null;
}

// --------------------------------------------------------------- live data
export function live(onState) {
  let busy = null, again = false;
  async function refresh() {
    if (busy) { again = true; return; }
    busy = (async () => {
      do {
        again = false;
        try { const st = await (await fetch("/api/state")).json(); onState(st); erpHeader(st); } catch (err) { console.warn("state", err); }
      } while (again);
      busy = null;
    })();
  }
  function connect() {
    const ws = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/ws/events`);
    ws.onmessage = () => refresh();
    ws.onclose = () => setTimeout(connect, 1500);
  }
  refresh(); connect();
  return refresh;
}

export const post = (url, body) => fetch(url, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body) })
  .then(r => r.json());

// small drawn icons (no unicode glyphs); the page, area and panel icons are in theme.js (window.audreyIcons)
const ICONS = {
  check: '<path d="M4 8.5l2.6 2.6L12 5.6" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>',
  cross: '<path d="M5 5l6 6M11 5l-6 6" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"/>',
  dot: '<circle cx="8" cy="8" r="3" fill="currentColor"/>',
  ring: '<circle cx="8" cy="8" r="4.5" fill="none" stroke="currentColor" stroke-width="1.6"/>',
  play: '<path d="M5 3.5v9l7.5-4.5z" fill="currentColor"/>',
  pause: '<path d="M4.5 3.5h2.5v9H4.5zM9 3.5h2.5v9H9z" fill="currentColor"/>',
  step: '<path d="M3.5 3.5v9l6-4.5zM10.5 3.5H13v9h-2.5z" fill="currentColor"/>',
  restart: '<path d="M3.5 8a4.5 4.5 0 1 0 1.4-3.3M3.5 2.5v3h3" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/>',
  mic: '<path d="M8 2.5a2 2 0 0 1 2 2v3.5a2 2 0 0 1-4 0V4.5a2 2 0 0 1 2-2zM4.5 7.5a3.5 3.5 0 0 0 7 0M8 11v2.5" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/>',
  arrow: '<path d="M3 8h9M9 4.5L12.5 8 9 11.5" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/>',
  // an ERPNext document, and "opens in the ERPNext window"
  doc: '<path d="M4 2.5h5.3L12 5.2v8.3H4zM9.3 2.5v2.7H12M6 8.2h4M6 10.7h2.8" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/>',
  out: '<path d="M9.5 2.5h4v4M13.5 2.5 8 8M11.5 9.5v3a1 1 0 0 1-1 1h-7a1 1 0 0 1-1-1v-7a1 1 0 0 1 1-1h3" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/>',
};
export function icon(name, cls = "ic") {
  return `<svg class="${cls}" viewBox="0 0 16 16" width="16" height="16" aria-hidden="true" focusable="false">${ICONS[name] || window.audreyIcons?.[name] || ""}</svg>`;
}

// ---------------------------------------------------------------- bike line
// Each station's state, read from the bikes on the line: a held bike is "missed", a bike with every
// step recorded is "done", a bike with steps still to do is "in progress", no bike is "waiting".
export const STATION_TONE = { done: "ok", "in progress": "wait", missed: "stop", waiting: "" };
export function bikeStations(state) {
  const line = state.bike_line, bikes = state.plant.bikes || {};
  return Object.entries(line.stations).map(([id, st]) => {
    const here = Object.entries(bikes).find(([, b]) => b.station === id && b.status === "on line");
    let status = "waiting", serial = null, bike = null;
    if (here) {
      [serial, bike] = here;
      const done = bike.done[id] || [];
      status = bike.held?.station === id ? "missed" : st.steps.every(s => done.includes(s.id)) ? "done" : "in progress";
    }
    return { id, name: st.name, steps: st.steps, status, serial, bike };
  });
}

// ----------------------------------------------------------- automation chain
// One row per sentence: what the gateway reported, step by step, in the order the events arrived.
// Heard → Understood → Looked up → Rule checked → Read back → Confirmed → Approved by → Written → ERPNext → Told
export function chains(state, story) {
  const C = cast(story), rows = new Map();
  for (const e of state.events) {
    if (e.type === "understood" && C.speakers.has(e.speaker) && e.entry_id) {
      rows.set(e.entry_id, { id: e.entry_id, speaker: e.speaker, at: e.at, heard: e.heard, seen: e.seen, seenAll: e.seen_all, action: e.action, fields: e.fields,
        lookup: [], rules: null, readback: null, confirmed: null, pending: null, decided: null, written: [], erp: [], told: [] });
      continue;
    }
    const r = e.entry_id && rows.get(e.entry_id) || (e.entry && rows.get(e.entry.id));
    if (!r) continue;
    if (e.type === "lookup") r.lookup.push(...e.items);
    else if (e.type === "rules") r.rules = e;
    else if (e.type === "entry" && e.entry.status === "read_back" && !r.readback) r.readback = e.entry.say;
    else if (e.type === "entry" && e.entry.status === "pending_approval" && !r.pending) r.pending = { role: e.entry.approver_role, say: e.entry.say };
    else if (e.type === "entry") r.final = e.entry.status;
    else if (e.type === "confirmed") r.confirmed = e;
    else if (e.type === "decided") r.decided = e;
    else if (e.type === "written") r.written.push(...e.records);
    else if (e.type === "erp") r.erp.push(e);
    else if (e.type === "notify") r.told.push(e);
  }
  return [...rows.values()];
}

export function summary(state, story, rows) {
  const C = cast(story);
  const said = state.events.filter(e => e.type === "utterance" && e.who === "worker" && C.speakers.has(e.speaker));
  const typed = said.filter(e => e.typed).length;
  const records = rows.flatMap(r => r.written);
  const systems = new Set(records.map(r => r.system));
  const told = new Set(rows.flatMap(r => r.told.flatMap(t => t.to)));
  const n = (k, one, many) => `${k} ${k === 1 ? one : many}`;
  return { sentences: said.length, records: records.length, systems: systems.size, told: told.size, typed,
    text: `${n(said.length, "sentence", "sentences")} → ${n(records.length, "record", "records")} in ${n(systems.size, "system", "systems")}, `
      + `${n(told.size, "person", "people")} told, ${typed ? n(typed, "line typed", "lines typed") : "nothing typed"}.` };
}

// ------------------------------------------------------------------ ERPNext
// What the link to the real ERPNext reported (audrey/erp/link.py): an `erp` event per handler run, with the documents
// it wrote ({doctype, name, url, what, docstatus}), how long ERPNext took, or ERPNext's reason for refusing. Changes
// people made in ERPNext itself arrive as `erp` events with status "change" (and may be followed by a `notify`).
// Every field is read defensively: other handlers add events of the same shape, and some fields may be missing.
export const ERP_WINDOW = "erpnext";       // every desk link opens in this one window, so the split screen stays two windows
export const DOCSTATUS = { 0: { word: "draft", tone: "wait" }, 1: { word: "submitted", tone: "ok" }, 2: { word: "cancelled", tone: "" } };
export const erpHost = url => { try { return new URL(url).host; } catch { return url || ""; } };
const escH = s => String(s ?? "").replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
export const erpMs = ms => (ms == null ? "" : ms < 1000 ? `${Math.round(ms)} ms` : `${(ms / 1000).toFixed(1)} s`);
export function deskUrl(state, d) {
  if (d.url) return d.url;
  const base = state.erp?.url; if (!base || !d.doctype || !d.name) return "";
  return `${base}/desk/${d.doctype.toLowerCase().replaceAll(" ", "-")}/${encodeURIComponent(d.name)}`;
}
// a link to one document in ERPNext's desk: "Purchase Receipt MAT-PRE-2026-00004", opening in the ERPNext window
export function docLink(state, d) {
  const url = deskUrl(state, d), label = `${escH(d.doctype || "Document")} <code>${escH(d.name || "?")}</code>`;
  return url ? `<a class="erp-doc" href="${escH(url)}" target="${ERP_WINDOW}" title="Open ${escH(d.doctype)} ${escH(d.name)} in ERPNext">${icon("doc")}${label}</a>`
    : `<span class="erp-doc">${icon("doc")}${label}</span>`;
}
// the documents ERPNext holds for some entries now: written, not since reversed; a later state of a document replaces an earlier one
export function erpDocs(state, ids) {
  const out = new Map();
  for (const e of state.events) {
    if (e.type !== "erp" || !e.ok || !ids.has(e.entry_id)) continue;
    for (const d of e.docs || []) {
      const k = `${d.doctype}/${d.name}`;
      if (e.status === "undone" || d.docstatus === 2) { const was = out.get(k); if (was) out.set(k, { ...was, docstatus: 2 }); continue; }
      out.set(k, { ...out.get(k), ...d, entry_id: e.entry_id, status: e.status });
    }
  }
  return [...out.values()];
}
const ERP_ORIGIN = /erp/i;
const changedBy = (state, who) => { if (!who) return ""; const id = String(who).split("@")[0]; return state.people?.[id]?.name || who; };
// changes people made in ERPNext, each the start of its own chain: what changed, by whom, and what followed from it
export function erpChanges(state) {
  const out = [];
  for (const e of state.events) {
    const fromErp = e.type === "erp" && (e.status === "change" || !e.entry_id);
    const notice = e.type === "notify" && !e.entry_id && (ERP_ORIGIN.test(e.source || e.from || e.origin || e.via || "") || e.doctype);
    const last = out[out.length - 1], key = `${e.doctype || ""}/${e.name || ""}`;
    if (fromErp) {
      // a second handler's report on the same change (within a few events) belongs to the same chain
      let c = last && last.key === key && e.seq - last.seq <= 4 ? last : null;
      if (!c) out.push(c = { key, at: e.at, doctype: e.doctype, name: e.name, url: e.url, area: e.area, what: "", ok: true, errors: [], docs: [], told: [] });
      c.seq = e.seq; c.by = c.by || changedBy(state, e.by || e.user || e.modified_by || e.changed_by);
      c.what = c.what || e.what || e.summary || e.message || ""; c.url = c.url || e.url;
      if (e.ok === false) { c.ok = false; c.errors.push({ step: e.step, error: e.error || "ERPNext gave no reason" }); }
      c.docs.push(...(e.docs || []));
    } else if (e.type === "notify" && !e.entry_id && last && (notice ? last.key === key || !e.doctype : true) && e.seq - last.seq <= 4) {
      last.told.push(e); last.seq = e.seq;    // the people Audrey told about it, right after the change arrived
    } else if (notice) {
      out.push({ key, seq: e.seq, at: e.at, doctype: e.doctype, name: e.name, url: e.url, area: e.area, by: changedBy(state, e.by || e.user),
        what: e.message || "", ok: true, errors: [], docs: [], told: [e] });
    }
  }
  return out;
}
// "ERPNext: stock of M8 bolt changed by Lakshmi" (or as much of it as the event said)
export function changeTitle(c) {
  const what = c.what || (c.doctype ? `${c.doctype} ${c.name || ""} changed`.trim() : "a document changed");
  return `ERPNext: ${what.charAt(0).toLowerCase() + what.slice(1)}${c.by ? ` · by ${c.by}` : ""}`;
}

// The header link to ERPNext, on every page, while the link is connected. With ?erp=split the page is laid out for
// half a 1440px screen and ERPNext opens as its own window on the other half (its desk refuses to be framed:
// it sends X-Frame-Options: SAMEORIGIN, and Audrey runs on another port).
export const erpSplit = (() => {
  const q = new URLSearchParams(location.search).get("erp");
  try { if (q === "split") sessionStorage.setItem("audrey-erp", "split"); else if (q === "off") sessionStorage.removeItem("audrey-erp"); return sessionStorage.getItem("audrey-erp") === "split"; }
  catch { return q === "split"; }
})();
if (erpSplit) document.documentElement.dataset.erp = "split";
export function openErp(url) {
  if (!erpSplit) return window.open(url, ERP_WINDOW);
  const W = screen.availWidth, H = screen.availHeight, L = screen.availLeft ?? 0, T = screen.availTop ?? 0, half = Math.round(W / 2);
  return window.open(url, ERP_WINDOW, `popup,left=${L + half},top=${T},width=${W - half},height=${H}`);
}
document.addEventListener("click", ev => {            // in split mode every desk link goes to the window on the right half
  const a = ev.target.closest?.(`a[target="${ERP_WINDOW}"]`);
  if (!a || !erpSplit || ev.button !== 0 || ev.metaKey || ev.ctrlKey || ev.shiftKey) return;
  ev.preventDefault(); openErp(a.href);
});
function erpHeader(s) {
  const h = document.querySelector("body > header"); if (!h) return;
  if (erpSplit) for (const n of h.querySelectorAll("nav a:not([title])")) n.title = n.textContent;   // the names are hidden there
  const E = s.erp || {}; let a = h.querySelector(".erp-open");
  if (!E.connected || !E.url) { a?.remove(); return; }
  if (!a) { a = el("a", "btn ghost erp-open"); a.target = ERP_WINDOW; const t = h.querySelector(".theme"); t.parentNode.insertBefore(a, t); }
  a.href = `${E.url}/desk`; a.title = `ERPNext at ${erpHost(E.url)}, signed in as ${E.user}${erpSplit ? ". Opens on the right half of the screen" : ""}`;
  const label = erpSplit ? "ERPNext beside" : "ERPNext";
  if (a.dataset.label !== label) { a.innerHTML = `${icon("out")}<span>${label}</span>`; a.dataset.label = label; a.setAttribute("aria-label", label); }
}
