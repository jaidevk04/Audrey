// The panel that is different on every plant area page: what that area's own work needs to see.
//   Line 1        Checklist   every station's steps for the bike on it, done or still to do, with readings
//   Line 2        Stock       line-side stock against its refill level, and the picks on their way
//   Moulding shop Lockout     each machine's lock points, the try-start, and whether it is safe to go in
//   Pump house    Round       every pump's reading against its limit, and the work orders raised
//   Effluent tank Entry       the gas test against the limits, the permit, who is inside, the next check-in
//   Dock          Deliveries  each invoice against what arrived, damage, shortage notes and stock
//   Office        Orders      sales orders booked by voice with their ERPNext Sales Order, and the MD's last question
// Everything is read from /api/state; nothing here changes the plant.
import { icon, personName, bikeStations, STATION_TONE } from "./common.js";

const esc = s => String(s ?? "").replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
const hm = at => (at || "").slice(11, 16);
const st = (word, tone = "") => `<span class="st" data-tone="${tone}">${esc(word)}</span>`;
const head = (title, right = "") => `<header><h3>${esc(title)}</h3>${right}</header>`;
const kv = rows => `<dl class="kv">${rows.filter(Boolean).map(([k, v]) => `<dt>${esc(k)}</dt><dd>${v}</dd>`).join("")}</dl>`;
const tick = (state, label, note = "") => `<li data-state="${state}"><span class="tk">${icon(state === "done" ? "check" : state === "bad" ? "cross" : "ring")}</span><span>${esc(label)}</span>${note ? `<small>${note}</small>` : ""}</li>`;
// a bar from 0 to `max`, with a mark at the limit (or a safe band between lo and hi)
const meter = (value, max, tone, { mark, lo, hi, min = 0 } = {}) => {
  const pct = v => Math.max(0, Math.min(100, ((v - min) / (max - min)) * 100));
  return `<div class="meter" data-tone="${tone}">${lo !== undefined ? `<i class="band" style="left:${pct(lo)}%;width:${pct(hi) - pct(lo)}%"></i>` : ""}
    ${value === null ? "" : lo !== undefined ? `<i class="pin" style="left:${pct(value)}%"></i>` : `<i class="fill" style="width:${pct(value)}%"></i>`}${mark !== undefined ? `<i class="mark" style="left:${pct(mark)}%"></i>` : ""}</div>`;
};

function checklist(s) {
  return bikeStations(s).map(stn => {
    const done = stn.bike?.done?.[stn.id] || [], held = stn.bike?.held?.station === stn.id;
    const firstMissing = stn.steps.find(x => !done.includes(x.id));
    const steps = stn.steps.map(x => {
      const v = stn.bike?.values?.[x.id], range = x.value ? `${x.value.min} to ${x.value.max} ${x.value.unit}` : "";
      return tick(!stn.serial ? "todo" : done.includes(x.id) ? "done" : held && x === firstMissing ? "bad" : "todo", x.name,
        v !== undefined ? `<b>${esc(v)} ${esc(x.value?.unit || "")}</b>${range ? ` · range ${esc(range)}` : ""}` : range ? `range ${esc(range)}` : "");
    }).join("");
    return `<section>${head(stn.name, st(stn.serial ? `Bike ${stn.serial} · ${stn.status}` : "no bike", STATION_TONE[stn.status]))}
      ${held ? `<p class="flag" data-tone="stop">Held here: ${esc(stn.bike.held.reason)}</p>` : ""}<ul class="ticks">${steps}</ul></section>`;
  }).join("");
}

function stock(s) {
  const P = s.plant;
  const stations = Object.entries(P.line_stock).map(([id, x]) => {
    const rows = Object.entries(x.items).map(([item, v]) => {
      const low = v.qty < v.min, max = Math.max(v.min * 3, v.qty);
      return `<div class="bar-row"><b>${esc(item)}</b><span class="num">${v.qty} ${esc(v.unit)}</span>${meter(v.qty, max, low ? "stop" : "ok", { mark: v.min })}
        <small>${low ? `Below the refill level of ${v.min}` : `Refill level ${v.min}`} · stores has ${P.stock[item]?.qty ?? "none"}</small></div>`;
    }).join("");
    return `<section>${head(x.name, st(Object.values(x.items).some(v => v.qty < v.min) ? "running low" : "stocked", Object.values(x.items).some(v => v.qty < v.min) ? "stop" : "ok"))}${rows}</section>`;
  }).join("");
  const picks = Object.entries(P.picks).reverse().map(([id, p]) => `<li><b>${esc(id)}</b> ${p.qty} ${esc(p.item)} to ${esc(P.line_stock[p.station_id]?.name || p.station_id)}
    ${st(p.status === "open" ? "on its way" : "delivered", p.status === "open" ? "wait" : "ok")}<small>asked by ${esc(personName(s, p.requested_by))} at ${hm(p.at)}${p.delivered_by ? ` · dropped by ${esc(personName(s, p.delivered_by))} at ${hm(p.delivered_at)}` : ""}</small></li>`).join("");
  return `${stations}<section>${head("Picks from stores")}${picks ? `<ul class="rows">${picks}</ul>` : '<p class="empty">No picks yet. When a station asks for a refill, the pick and its delivery show here.</p>'}</section>`;
}

function lockout(s, area) {
  const P = s.plant;
  return area.places.map(id => {
    const m = P.machines[id], entry = Object.entries(P.lockout_permits).find(([, p]) => p.machine_id === id && p.status === "open"), permit = entry?.[1];
    const tone = { running: "ok", down: "stop", "locked out": "warn" }[m.status] || "wait";
    const all = permit && m.lockout_list.every(pt => pt.id in permit.locks), safe = all && permit.zero_energy;
    const locks = m.lockout_list.map(pt => { const l = permit?.locks?.[pt.id];
      return tick(l ? "done" : permit ? "bad" : "todo", pt.name, l ? `locked by ${esc(personName(s, l.by))} at ${hm(l.at)}` : permit ? "<b>not locked</b>" : ""); }).join("");
    const order = Object.entries(P.orders).find(([, o]) => o.machine_id === id && o.qty_left > 0);
    const wos = Object.entries(P.work_orders).filter(([, w]) => w.machine_id === id && w.status === "open");
    return `<section>${head(m.name, st(m.status, tone))}
      ${permit ? `<p class="flag" data-tone="${safe ? "ok" : "stop"}">${safe ? "Safe to work inside: every point locked and the try-start showed no movement." : all ? "Every point is locked. The try-start has not been confirmed yet." : "Do not go in: a lock point is still live."}</p>` : ""}
      <ul class="ticks">${locks}${permit ? tick(permit.zero_energy ? "done" : "todo", "Try-start: no movement", permit.zero_energy ? "confirmed" : "not yet confirmed") : ""}</ul>
      ${kv([permit && ["Permit", `${esc(entry[0])} · approved by ${esc(personName(s, permit.approved_by))} at ${hm(permit.opened_at)}`], !permit && ["Permit", "none open"],
        order && ["Order", `${esc(order[0])} · ${esc(order[1].part)} · ${order[1].qty_left} left · due ${esc(order[1].due)}`],
        ...wos.map(([wid, w]) => ["Work order", `${esc(wid)} · ${esc(w.problem)}`])])}</section>`;
  }).join("");
}

function round(s) {
  const P = s.plant, r = P.inspection_rounds["R-1"], latest = {};
  for (const rd of Object.values(P.readings)) if (rd.parameter === "vibration") latest[rd.machine_id] = rd;
  const rows = r.machines.map(id => {
    const m = P.machines[id], limit = m.limits?.vibration, rd = latest[id], high = rd && limit && rd.value > limit;
    return `<div class="bar-row tight"><b>${esc(m.name)}</b><span class="num">${rd ? `${rd.value} mm/s` : "not read"}</span>${meter(rd ? rd.value : null, limit * 1.6, high ? "stop" : rd ? "ok" : "", { mark: limit })}
      ${rd?.note ? `<small>${esc(rd.note)}</small>` : ""}</div>`;
  }).join("");
  const wos = Object.entries(P.work_orders).filter(([, w]) => r.machines.includes(w.machine_id)).map(([id, w]) => `<li><b>${esc(id)}</b> ${esc(P.machines[w.machine_id].name)}
    ${st(w.status, w.status === "open" ? "stop" : "ok")}<small>${esc(w.problem)} · raised for ${esc(personName(s, w.opened_by))} at ${hm(w.opened_at)}</small></li>`).join("");
  const left = r.machines.filter(id => !r.done.includes(id));
  return `<section>${head("Vibration round", st(r.status === "closed" ? "closed" : `${r.done.length} of ${r.machines.length} read`, r.status === "closed" ? "ok" : "wait"))}
    <p class="note">Limit ${P.machines[r.machines[0]].limits?.vibration} mm/s, marked on each bar.${left.length && r.status !== "closed" ? ` Still to read: ${left.map(id => esc(P.machines[id].name)).join(", ")}.` : ""}</p>${rows}</section>
    <section>${head("Work orders from this round")}${wos ? `<ul class="rows">${wos}</ul>` : '<p class="empty">None. A reading above the limit raises one by itself and tells the planner.</p>'}</section>`;
}

function entry(s) {
  const P = s.plant, space = s.reference.spaces["TANK-2"], L = space.limits;
  const permits = Object.entries(P.entry_permits), open = permits.find(([, p]) => p.status === "open"), last = open || permits[permits.length - 1];
  const asked = [...s.entries].reverse().find(e => e.kind === "request_confined_entry");
  const gas = last?.[1].readings?.slice(-1)[0] || (asked && { oxygen_pct: asked.fields.oxygen_pct, h2s_ppm: asked.fields.h2s_ppm, at: asked.created_at });
  const o2 = gas?.oxygen_pct, h2s = gas?.h2s_ppm, o2ok = o2 >= L.oxygen_min && o2 <= L.oxygen_max, h2sok = h2s <= L.h2s_max;
  const p = last?.[1];
  return `<section>${head(space.name, st(open ? `${personName(s, open[1].entrant)} inside` : "nobody inside", open ? "warn" : "ok"))}
    ${asked?.status === "blocked" ? `<p class="flag" data-tone="stop">Entry refused: ${esc(asked.say)}</p>` : ""}
    <div class="bar-row"><b>Oxygen</b><span class="num">${o2 === undefined ? "no test yet" : `${o2} %`}</span>${meter(o2 ?? null, 25, o2 === undefined ? "" : o2ok ? "ok" : "stop", { lo: L.oxygen_min, hi: L.oxygen_max, min: 16 })}<small>Safe between ${L.oxygen_min} and ${L.oxygen_max} %</small></div>
    <div class="bar-row"><b>Hydrogen sulphide</b><span class="num">${h2s === undefined ? "no test yet" : `${h2s} ppm`}</span>${meter(h2s ?? null, L.h2s_max * 2, h2s === undefined ? "" : h2sok ? "ok" : "stop", { mark: L.h2s_max })}<small>Limit ${L.h2s_max} ppm</small></div>
    ${gas ? `<p class="note">Gas test at ${hm(gas.at)}.</p>` : ""}</section>
    <section>${head("Entry permit", p ? st(p.status, p.status === "open" ? "warn" : "ok") : "")}
    ${p ? kv([["Permit", esc(last[0])], ["Entrant", esc(personName(s, p.entrant))], ["Approved by", esc(personName(s, p.approved_by))], ["Went in", hm(p.entered_at)],
        ["Last check-in", hm(p.last_check_in)], p.status === "open" && ["Next check-in", `<b>${hm(p.next_check_in)}</b>${p.missed ? ` · ${st(p.missed > 1 ? "missed: rescue alert sent" : "due now", "stop")}` : ""}`],
        p.exited_at && ["Out", hm(p.exited_at)]]) : `<p class="empty">No permit. Entry needs a gas test inside the limits and the safety officer's approval; then a check-in every ${space.check_in_minutes} minutes.</p>`}</section>`;
}

function deliveries(s) {
  const P = s.plant;
  const rows = Object.entries(s.reference.invoices).map(([no, inv]) => {
    const grn = Object.entries(P.goods_receipts).find(([, g]) => g.invoice_no === no), g = grn?.[1];
    const waiting = s.entries.find(e => e.kind === "record_goods_receipt" && e.status === "pending_approval" && String(e.fields.invoice_no) === no);
    const note = Object.entries(P.discrepancy_notes).find(([, d]) => d.invoice_no === no);
    const got = g ? g.accepted_qty : waiting ? waiting.fields.received_qty : null, short = got !== null && got < inv.qty;
    return `<section>${head(`Invoice ${no}`, st(g ? (short ? "received short" : "received") : waiting ? "held for stores" : "not arrived", g ? (short ? "warn" : "ok") : waiting ? "warn" : ""))}
      <div class="bar-row"><b>${esc(inv.item)}</b><span class="num">${got === null ? `0 of ${inv.qty}` : `${got} of ${inv.qty}`} ${esc(inv.unit)}</span>${meter(got ?? 0, inv.qty, short ? "warn" : "ok")}
      <small>${esc(inv.supplier)} · PO ${esc(inv.po)}</small></div>
      ${kv([g && ["Receipt", `${esc(grn[0])} · by ${esc(personName(s, g.received_by))} at ${hm(g.at)}${g.accepted_by ? ` · accepted by ${esc(personName(s, g.accepted_by))}` : ""}`],
        (g?.damaged_qty || waiting?.fields.damaged_qty) && ["Damaged", `${g?.damaged_qty ?? waiting.fields.damaged_qty} ${esc(inv.unit)}`],
        note && ["Shortage note", `${esc(note[0])} · ${note[1].shortage} short on the supplier's invoice`], ["In stock now", `${P.stock[inv.item]?.qty ?? 0} ${esc(inv.unit)}`]])}</section>`;
  }).join("");
  return rows;
}

// Office: the sales orders booked by voice (each with its ERPNext Sales Order), and the last question the MD asked
const SO_WORD = { committed: ["booked", "ok"], pending_approval: ["waiting for the sales manager", "warn"], blocked: ["refused", "stop"],
  rejected: ["rejected", "stop"], expired: ["expired", "stop"], read_back: ["read back", "wait"], cancelled: ["cancelled", ""] };
const erpLink = d => `<a href="${esc(d.url)}" target="_blank" rel="noopener">${esc(d.name)}</a> ${esc(["draft", "submitted", "removed"][d.docstatus] || "")}`;
function orders(s) {
  const P = s.plant, so = s.entries.filter(e => e.kind === "book_sales_order" && SO_WORD[e.status]).reverse();
  const docsOf = id => s.events.filter(e => e.type === "erp" && e.entry_id === id).flatMap(e => e.docs || []);
  const rows = so.map(e => {
    const [word, tone] = SO_WORD[e.status], f = e.fields, key = s.receipts.find(r => r.table === "sales_orders" && r.entry_id === e.id)?.key, row = key && P.sales_orders?.[key];
    const doc = docsOf(e.id).slice(-1)[0], err = s.events.filter(x => x.type === "erp" && x.entry_id === e.id && !x.ok).slice(-1)[0];
    return `<li><b>${esc(row?.customer || f.customer)}</b>${st(word, tone)}<small>${f.qty} ${esc(row?.item || f.item)} · delivery ${esc(row?.delivery_date || f.delivery)}${f.discount_pct ? ` · ${f.discount_pct} % off` : ""}${row ? ` · ${Math.round(row.net).toLocaleString("en-IN")} rupees` : ""}</small>
      <small>${key ? `${esc(key)} · ` : ""}by ${esc(personName(s, e.speaker))} at ${hm(e.created_at)}${e.approver ? ` · approved by ${esc(personName(s, e.approver))}` : e.status === "pending_approval" ? ` · ${esc(oneLine(e.warnings[0]))}` : ""}</small>
      ${doc ? `<small>ERPNext: ${erpLink(doc)}</small>` : err ? `<small>ERPNext refused: ${esc(err.error)}</small>` : e.status === "blocked" ? `<small>${esc(e.say)}</small>` : ""}</li>`;
  }).join("");
  const booked = Object.keys(P.sales_orders || {}).length, waiting = so.filter(e => e.status === "pending_approval").length;
  const ask = [...s.events].reverse().find(e => e.type === "lookup" && !e.entry_id && e.question === "order_delay");
  const said = ask && s.events.find(u => u.seq > ask.seq && u.type === "utterance" && u.who === "audrey" && u.speaker === ask.speaker);
  const facts = ask ? ask.items.map(i => `<li><span>${esc(i.found)}</span>${i.url ? `<a href="${esc(i.url)}" target="_blank" rel="noopener">${esc(i.name)}</a>` : ""}<small>${esc(i.system)}</small></li>`).join("") : "";
  return `<section>${head("Sales orders", st(waiting ? `${waiting} waiting` : `${booked} booked`, waiting ? "warn" : booked ? "ok" : ""))}
      ${rows ? `<ul class="rows">${rows}</ul>` : '<p class="empty">No orders yet. When the sales desk books one by voice, it shows here with its Sales Order in ERPNext.</p>'}</section>
    <section>${head("Last question", ask ? st("nothing written", "") : "")}
      ${ask ? `<p class="note">${esc(personName(s, ask.speaker))} asked at ${hm(ask.at)}. Audrey read these in ERPNext as they stood then.</p><ul class="rows">${facts}</ul>${said ? `<p class="note">“${esc(said.english || said.text)}”</p>` : ""}`
        : '<p class="empty">Nobody has asked yet. When the MD asks why an order is late, each record Audrey read shows here with its link.</p>'}</section>`;
}
const oneLine = t => String(t || "").split(/(?<=\.)\s/)[0];

const PANELS = {
  bike: { tab: "Checklist", ic: "clipboard", draw: checklist },
  line2: { tab: "Stock", ic: "box", draw: stock },
  mould: { tab: "Lockout", ic: "lock", draw: lockout },
  pumps: { tab: "Round", ic: "gauge", draw: round },
  tank: { tab: "Entry", ic: "gauge", draw: entry },
  dock: { tab: "Deliveries", ic: "truck", draw: deliveries },
  office: { tab: "Orders", ic: "clipboard", draw: orders },
};
export function areaPanel(area) {
  const p = PANELS[area.zone]; let shown = "";
  return { tab: p.tab, ic: p.ic, draw(state, host) { const html = p.draw(state, area); if (html !== shown) { host.innerHTML = html; shown = html; } } };
}
