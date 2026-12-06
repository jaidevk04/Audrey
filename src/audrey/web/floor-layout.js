// Where everything is on the plant floor, shared by the 3D view and the flat fallback drawing.
// Units are drawing units (a 1200 x 780 sheet); the 3D view divides by 40 to get metres-ish.

export const ZONES = [
  { id: "bike", name: "Line 1", story: "bike-brake-miss", r: [20, 20, 1160, 175] },
  { id: "mould", name: "Moulding shop", story: "lockout", r: [20, 215, 560, 250] },
  { id: "pumps", name: "Pump house", story: "pump-round", r: [600, 215, 580, 250] },
  { id: "tank", name: "Effluent tank", story: "low-oxygen", r: [20, 485, 270, 180] },
  { id: "dock", name: "Dock 1 and stores", story: "dock-deliveries", r: [310, 485, 450, 180] },
  { id: "line2", name: "Line 2", story: null, r: [780, 485, 400, 180] },
  { id: "phone", name: "On the phone", story: null, r: [20, 685, 1160, 75] },
  { id: "office", name: "Office", story: "office-sales-order", r: [20, 800, 600, 200] },   // its own page only, below the shop floor
];

export const BOX = { M4: [40, 255, 250, 190], M6: [310, 255, 250, 190], "TANK-2": [55, 520, 200, 120], "DOCK-1": [330, 525, 230, 120],
  STORES: [580, 525, 160, 120], "ST-3": [800, 530, 180, 105], "ST-5": [990, 530, 175, 105] };
for (let i = 0; i < 5; i++) BOX[`L1-S${i + 1}`] = [40 + i * 228, 55, 210, 125];
for (let i = 0; i < 10; i++) BOX[`P${i + 1}`] = [632 + (i % 5) * 110, 255 + Math.floor(i / 5) * 98, 76, 76];
Object.assign(BOX, { "SALES-DESK": [70, 850, 200, 110], "MD-DESK": [370, 850, 200, 110] });

export const SPOT = id => { const b = BOX[id]; return b ? [b[0] + b[2] / 2, b[1] + b[3] + 13] : id === "PUMP-HOUSE" ? [1120, 452] : null; };

// Each person: where they are now, read from the plant: their station, the place of their latest piece
// of work, inside the tank while their entry permit is open, or on the phone (supervisors).
export function peoplePositions(state) {
  const P = state.plant, out = {};
  const pending = state.entries.filter(e => e.status === "pending_approval");
  const tank = Object.values(P.entry_permits).find(p => p.status === "open");
  const latestOf = {}; for (const e of state.entries) latestOf[e.speaker] = e;
  const crowd = {}; let phone = 0;
  for (const [id, p] of Object.entries(state.people)) {
    let at = p.station;
    const e = latestOf[id];
    if (e && BOX[e.location] && e.kind !== "move_job" && !e.location.startsWith("L1-")) at = e.location;
    const inside = tank?.entrant === id;
    if (inside) at = "TANK-2";
    const spot = SPOT(at);
    const base = { name: p.name, role: p.role, stopped: e?.status === "blocked" };
    if (!spot) { out[id] = { ...base, at: "phone", x: 40 + phone++ * 142, y: 732, phone: true, asked: pending.some(x => x.approver_role === p.role) }; continue; }
    const n = crowd[at] = (crowd[at] || 0) + 1;
    out[id] = inside ? { ...base, at, x: BOX["TANK-2"][0] + 100, y: BOX["TANK-2"][1] + 60, inside: true }
      : { ...base, at, x: spot[0] - 40 + (n - 1) * 84, y: spot[1] };
  }
  return out;
}

export function latestEntry(state) {
  const ev = [...state.events].reverse().find(e => e.type === "entry");
  return ev && state.entries.find(e => e.id === ev.entry.id);
}

// which areas of the plant a scenario's 3D scene shows: only its own, never the whole floor
const AREAS = { bike: ["bike"], pumps: ["pumps"], dock: ["dock"], "line-stock": ["line2", "dock"], moulding: ["mould"], tank: ["tank"], warranty: ["mould"], office: ["office"] };
const EXTRA = { "night-breakdown": ["dock"] };
export const areasFor = (picture, id) => [...(AREAS[picture] || []), ...(EXTRA[id] || [])];

// The plant's areas: each is a page (/twin/<id>) showing its own zone, its places and the scenarios with `area: <id>`.
export const PLANT_AREAS = [
  { id: "line-1", icon: "bike", zone: "bike", name: "Line 1", sub: "Final assembly of the commuter motorcycle, five stations.", places: [1, 2, 3, 4, 5].map(i => `L1-S${i}`) },
  { id: "line-2", icon: "gear", zone: "line2", name: "Line 2", sub: "Engine housing sub-assembly for the bike, with parts kept line-side.", places: ["ST-3", "ST-5"] },
  { id: "moulding", icon: "press", zone: "mould", name: "Moulding shop", sub: "Injection moulding of the bike's housing and gear covers.", places: ["M4", "M6"] },
  { id: "pump-house", icon: "pump", zone: "pumps", name: "Pump house", sub: "Cooling-water pumps for the moulding shop, on a daily round.", places: [...Array(10)].map((_, i) => `P${i + 1}`).concat("PUMP-HOUSE") },
  { id: "tank", icon: "tank", zone: "tank", name: "Effluent tank", sub: "The plant's wash-water treatment tank, a confined space.", places: ["TANK-2"] },
  { id: "dock", icon: "truck", zone: "dock", name: "Dock and stores", sub: "Where bearings, seals and fasteners arrive and are kept.", places: ["DOCK-1", "STORES"] },
  { id: "office", icon: "office", zone: "office", name: "Office", sub: "The sales and planning desk: customer orders, and the managing director.", places: ["SALES-DESK", "MD-DESK"] },
];
// who and what belongs to an area right now: the people working there, its entries, and what waits for an approval
export function areaScope(state, area, pos = peoplePositions(state)) {
  const here = new Set(area.places);
  const floor = Object.keys(pos).filter(id => here.has(pos[id].at) || (area.zone === "pumps" && state.people[id].station === "PUMP-HOUSE" && !pos[id].phone));
  const entries = state.entries.filter(e => here.has(e.location) || (floor.includes(e.speaker) && !e.location));
  return { pos, floor, entries, pending: entries.filter(e => e.status === "pending_approval") };
}
