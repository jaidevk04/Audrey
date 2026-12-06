// One area of Audrey's plant as a 3D digital twin: modelled machines, steelwork, handrails and pipework on a
// drafting-grid floor, lit like a studio, with a perspective camera (Iso / Top / Close / Follow) and switches
// for the zone outlines, the paths and the labels. Every colour comes from the page's theme tokens.
// Each scenario page builds only its own areas (`areas`), so a page never shows the whole plant at once.
// It only shows /api/state; it cannot change the plant.
import * as THREE from "three";
import { OrbitControls } from "./vendor/OrbitControls.js";
import { ZONES, BOX, SPOT, peoplePositions, latestEntry } from "./floor-layout.js";
import { bikeStations, STATION_TONE, decision, personName } from "./common.js";

const X = x => (x - 600) / 40, Z = y => (y - 380) / 40, L = v => v / 40;
const css = (n, f) => { const v = getComputedStyle(document.documentElement).getPropertyValue(n).trim(); try { return new THREE.Color(v || f); } catch { return new THREE.Color(f); } };
const cap = t => t.charAt(0).toUpperCase() + t.slice(1);
const TOP = 0.04;            // height of a zone's floor pad: everything stands on it
const FRONT = 18;            // the pad reaches this far (drawing units) past the zone, where people stand
const HALL = 4.3;            // height of the steelwork behind each area
const UP = new THREE.Vector3(0, 1, 0), BLACK = new THREE.Color(0);
const VIEWS = { iso: [0.5, 0.6, 0.9], top: [0, 1, 0.04], close: [0.55, 0.48, 0.9], follow: [0.55, 0.48, 0.9] };
const VIEW_HELP = { iso: "The whole area from the front corner", top: "Straight down, like the plan", close: "Close to the latest decision", follow: "Stay with the person speaking" };

export class FloorScene {
  constructor(host, { areas, cast, bubble = true } = {}) {
    this.host = host; this.cast = cast || new Set(); this.showBubble = bubble;
    // the zones to build; the phone strip (supervisors away from the floor) sits under them, as wide as they are
    const want = new Set(areas || ZONES.map(z => z.id)), floor = ZONES.filter(z => want.has(z.id) && z.id !== "phone");
    const bx = Math.min(...floor.map(z => z.r[0])), by = Math.min(...floor.map(z => z.r[1]));
    const bw = Math.max(...floor.map(z => z.r[0] + z.r[2])) - bx, bh = Math.max(...floor.map(z => z.r[1] + z.r[3])) - by;
    this.zones = floor.map(z => ({ ...z }));
    if (want.has("phone")) this.zones.push({ ...ZONES.find(z => z.id === "phone"), r: [bx, by + bh + FRONT + 12, Math.max(bw, 300), 75] });
    this.has = id => this.zones.some(z => z.id === id);
    this.motion = !matchMedia("(prefers-reduced-motion: reduce)").matches;
    const r = this.renderer = new THREE.WebGLRenderer({ antialias: true });
    r.setPixelRatio(Math.min(devicePixelRatio, 2)); r.shadowMap.enabled = true; r.shadowMap.type = THREE.PCFSoftShadowMap;
    r.outputColorSpace = THREE.SRGBColorSpace; r.toneMapping = THREE.NeutralToneMapping; r.toneMappingExposure = 1.05;
    r.domElement.setAttribute("aria-hidden", "true"); r.domElement.className = "f3-canvas";
    host.append(r.domElement);
    this.layer = Object.assign(document.createElement("div"), { className: "f3-labels" }); host.append(this.layer);
    this.scene = new THREE.Scene();
    this.cam = new THREE.PerspectiveCamera(30, 1, 0.5, 400);
    this.controls = new OrbitControls(this.cam, r.domElement);
    Object.assign(this.controls, { enableDamping: true, dampingFactor: 0.1, minPolarAngle: 0.02, maxPolarAngle: 1.42, minDistance: 5, maxDistance: 120,
      minAzimuthAngle: -1.35, maxAzimuthAngle: 1.35, screenSpacePanning: true });
    // a drag is the viewer's own view: stop flying, and leave the preset (Follow keeps following while you turn)
    this.controls.addEventListener("start", () => { this.fly = null; if (this.view !== "follow") this._mark(null); });
    this.labels = []; this.people = new Map(); this.assets = {}; this.mats = {}; this.t = 0;
    this.ambient = [];      // the area's everyday motion: (t, dt) => {} run every frame; each one reads the plant's state to know whether to move
    this.show = { zones: true, paths: true, labels: true };
    this._palette(); this._lights(); this._build(); this._bar();
    // the page's colour theme drives the scene: recolour when it changes (theme.js fires "themechange")
    this._onScheme = () => requestAnimationFrame(() => { this._palette(); this._recolor(); });
    document.addEventListener("themechange", this._onScheme);
    new ResizeObserver(() => this.resize()).observe(host);
    this.resetView();
    this.last = performance.now();
    document.addEventListener("visibilitychange", () => r.setAnimationLoop(document.hidden ? null : n => this.frame(n)));
    r.setAnimationLoop(n => this.frame(n));
  }

  // ------------------------------------------------------------------ look
  _palette() {
    // card = light housings, line = dark steel, panel = floor pads, rail = safety yellow, pop = painted parts, warm = hot and hand-operated parts
    const c = this.c || (this.c = {});
    const set = (k, n, f) => (c[k] ? c[k].copy(css(n, f)) : (c[k] = css(n, f)));
    set("bg", "--bg", "#f2f0eb"); set("panel", "--model-base", "#faf9f5"); set("card", "--model", "#dfe4e2"); set("line", "--model-dark", "#4b5d60");
    set("rail", "--model-rail", "#e5a50a"); set("pop", "--model-pop", "#12858a"); set("warm", "--model-warm", "#d9603a");
    set("ink", "--ink", "#16201f"); set("muted", "--muted", "#5a6664"); set("accent", "--accent", "#0c6b6e");
    set("ok", "--ok", "#1f7a3a"); set("warn", "--warn", "#955a00"); set("stop", "--stop", "#b3261e"); set("wait", "--wait", "#1f5fa8");
    c.tyre = c.tyre || new THREE.Color("#22292a");
    this.dark = c.bg.getHSL({}).l < 0.3;
    this.scene.background = c.bg;
    this.envI = this.dark ? 0.45 : 0.9;    // dark theme: softer reflections
    if (this.scene.environment) this.scene.environmentIntensity = this.envI;
  }
  // softbox reflections, key / fill / rim lights and a drafting-grid floor
  _lights() {
    const env = new THREE.Scene(); env.background = new THREE.Color(0xdce2ea);
    const box = (w, h, pos, hex, gain) => { const m = new THREE.Mesh(new THREE.PlaneGeometry(w, h), new THREE.MeshBasicMaterial({ color: new THREE.Color(hex).multiplyScalar(gain), side: THREE.DoubleSide })); m.position.set(...pos); m.lookAt(0, 0, 0); env.add(m); };
    box(18, 12, [2, 16, 4], 0xffffff, 2.35); box(5, 14, [-14, 5, 7], 0xe4efff, 2.0); box(5, 14, [14, 5, -5], 0xfff1e0, 1.7); box(20, 3, [0, 2.5, 15], 0xffffff, 1.35);
    const pm = new THREE.PMREMGenerator(this.renderer); this.scene.environment = pm.fromScene(env, 0.025).texture; pm.dispose(); this.scene.environmentIntensity = this.envI;
    const key = this.key = new THREE.DirectionalLight(0xffffff, 2.3); key.castShadow = true; key.shadow.mapSize.set(2048, 2048);
    key.shadow.bias = -0.0005; key.shadow.normalBias = 0.022; key.shadow.radius = 5;
    this.scene.add(key, key.target);
    const fill = new THREE.DirectionalLight(0xdce8ff, 0.9); fill.position.set(-14, 8, 6); this.scene.add(fill);
    const rim = new THREE.DirectionalLight(0xfff0dc, 0.8); rim.position.set(-6, 10, -14); this.scene.add(rim);
    this.scene.add(new THREE.HemisphereLight(0xffffff, 0xc3cbd6, 0.68));
  }
  _floor() {
    const floor = new THREE.Mesh(new THREE.PlaneGeometry(240, 240), new THREE.ShaderMaterial({
      uniforms: { uBg: { value: new THREE.Color() }, uFloor: { value: new THREE.Color() }, uLine: { value: new THREE.Color() }, uC: { value: new THREE.Vector2() } },
      vertexShader: "varying vec3 vW; void main(){ vec4 w = modelMatrix*vec4(position,1.0); vW = w.xyz; gl_Position = projectionMatrix*viewMatrix*w; }",
      fragmentShader: `uniform vec3 uBg; uniform vec3 uFloor; uniform vec3 uLine; uniform vec2 uC; varying vec3 vW;
        float gl(float x, float w){ float f = abs(fract(x-0.5)-0.5)/max(fwidth(x),1e-4); return 1.0-min(f/w,1.0); }
        void main(){ float d = length(vW.xz - uC);
          float g = (max(gl(vW.x*2.0,0.8), gl(vW.z*2.0,0.8))*0.2 + max(gl(vW.x*0.5,1.15), gl(vW.z*0.5,1.15))*0.38) * (1.0-smoothstep(16.0,36.0,d));
          gl_FragColor = vec4(mix(mix(uFloor,uLine,g), uBg, smoothstep(22.0,52.0,d)), 1.0); }`,
      toneMapped: false }));
    floor.rotation.x = -Math.PI / 2; floor.position.y = -0.02; this.scene.add(floor); this.gridFloor = floor;
    this._gridColors();
    const ground = new THREE.Mesh(new THREE.PlaneGeometry(120, 90), new THREE.ShadowMaterial({ color: 0x1c2628, opacity: 0.2 }));
    ground.rotation.x = -Math.PI / 2; ground.position.y = -0.01; ground.receiveShadow = true; this.scene.add(ground); this.ground = ground;
  }
  _gridColors() {
    const u = this.gridFloor?.material.uniforms; if (!u) return;
    u.uBg.value.copy(this.c.bg); u.uFloor.value.copy(this.c.bg).lerp(this.c.ink, 0.03); u.uLine.value.copy(this.c.bg).lerp(this.c.ink, 0.15);
  }
  // one shared material per palette colour; `own` for a part whose colour follows the plant (a lamp, a lock, a vest)
  mat(key, own) {
    if (!own && this.mats[key]) return this.mats[key];
    const steel = key === "line" || key === "tyre";
    const m = new THREE.MeshStandardMaterial({ color: this.c[key].clone(), metalness: steel ? 0.5 : key === "card" ? 0.3 : 0.12, roughness: steel ? 0.48 : key === "panel" ? 0.85 : 0.5 });
    m.userData.key = key;       // so a theme change can recolour it
    if (!own) this.mats[key] = m;
    return m;
  }
  flat(key, opacity = 1) {     // unlit: floor markings, screens, lamps that are simply on
    const m = new THREE.MeshBasicMaterial({ color: this.c[key].clone(), transparent: opacity < 1, opacity, depthWrite: opacity >= 1, polygonOffset: true, polygonOffsetFactor: -2, polygonOffsetUnits: -2 });
    m.userData.key = key; return m;
  }
  paint(mesh, key, glow = 0) {
    const m = mesh.material, c = this.c[key] || this.c.line; m.color.copy(c);
    if (m.emissive) { m.emissive.copy(glow ? c : BLACK); m.emissiveIntensity = glow; }
  }
  // ---- parts: a mesh, a box, a cylinder along an axis, a pipe through points, a handrail, floor markings
  add(geo, key, x, y, z, parent, o = {}) {
    const m = new THREE.Mesh(geo, o.mat || this.mat(key, o.own)); m.position.set(x, y, z);
    m.castShadow = o.shadow !== false; m.receiveShadow = true;
    (parent || this.scene).add(m); return m;
  }
  box(w, h, d, key, x, y, z, parent, o) { return this.add(new THREE.BoxGeometry(w, h, d), key, x, y, z, parent, o); }
  cyl(r, len, key, x, y, z, parent, o = {}) {
    const m = this.add(new THREE.CylinderGeometry(o.r2 ?? r, r, len, o.seg || 20), key, x, y, z, parent, o);
    if (o.axis === "x") m.rotation.z = Math.PI / 2; else if (o.axis === "z") m.rotation.x = Math.PI / 2;
    return m;
  }
  ring(r, tube, key, x, y, z, parent, o = {}) {
    const m = this.add(new THREE.TorusGeometry(r, tube, 8, o.seg || 40, o.arc || Math.PI * 2), key, x, y, z, parent, o);
    if (o.flat !== false) m.rotation.x = Math.PI / 2;
    return m;
  }
  tube(pts, r, key, parent, o) {
    const v = pts.map(p => new THREE.Vector3(...p));
    for (let i = 0; i < v.length - 1; i++) {
      const a = v[i], b = v[i + 1], m = this.add(new THREE.CylinderGeometry(r, r, a.distanceTo(b), 12), key, 0, 0, 0, parent, o);
      m.position.copy(a).add(b).multiplyScalar(0.5); m.quaternion.setFromUnitVectors(UP, b.clone().sub(a).normalize());
      if (i) this.add(new THREE.SphereGeometry(r * 1.08, 12, 8), key, a.x, a.y, a.z, parent, o);
    }
  }
  rail(pts, parent, h = 1, key = "rail") {
    for (let i = 0; i < pts.length - 1; i++) {
      const [ax, az] = pts[i], [bx, bz] = pts[i + 1], n = Math.max(1, Math.round(Math.hypot(bx - ax, bz - az) / 1.4));
      for (let k = i ? 1 : 0; k <= n; k++) this.cyl(0.035, h, key, ax + ((bx - ax) * k) / n, h / 2, az + ((bz - az) * k) / n, parent, { seg: 8 });
      for (const y of [h, h * 0.55]) this.tube([[ax, y, az], [bx, y, bz]], 0.028, key, parent, { shadow: y === h });
    }
  }
  _rr(w, h, r) {   // a rounded rectangle on the floor, centred
    const s = new THREE.Shape(), x = -w / 2, y = -h / 2; r = Math.min(r, w / 2, h / 2);
    s.moveTo(x + r, y); s.lineTo(x + w - r, y); s.quadraticCurveTo(x + w, y, x + w, y + r); s.lineTo(x + w, y + h - r); s.quadraticCurveTo(x + w, y + h, x + w - r, y + h);
    s.lineTo(x + r, y + h); s.quadraticCurveTo(x, y + h, x, y + h - r); s.lineTo(x, y + r); s.quadraticCurveTo(x, y, x + r, y);
    return s;
  }
  decal(shape, mat, x, y, z, parent) {
    const m = new THREE.Mesh(new THREE.ShapeGeometry(shape, 10), mat); m.rotation.x = -Math.PI / 2; m.position.set(x, y, z); m.receiveShadow = !!mat.isMeshStandardMaterial;
    (parent || this.scene).add(m); return m;
  }
  outline(w, h, r, t, mat, x, z, parent) {
    const s = this._rr(w, h, r); s.holes.push(this._rr(w - 2 * t, h - 2 * t, Math.max(0.02, r - t)));
    return this.decal(s, mat, x, TOP + 0.012, z, parent);
  }
  label(html, kind, point, extra = {}) {
    const e = document.createElement(kind === "zone" && extra.href ? "a" : "div");
    e.className = `f3-tag f3-${kind}`; e.innerHTML = html; if (extra.href) { e.href = extra.href; e.setAttribute("aria-label", extra.aria || ""); }
    this.layer.append(e);
    const it = { e, kind, point, prio: { bubble: 5, asset: 2, person: 3, zone: 0.5 }[kind] ?? 0, dirty: true, html, ...extra };
    this.labels.push(it); return it;
  }
  set(it, html) { if (it.html !== html) { it.e.innerHTML = html; it.html = html; it.dirty = true; } }
  at(x, z) { const g = new THREE.Group(); g.position.set(x, TOP, z); this.scene.add(g); return g; }

  // the view presets and the layer switches, bottom-left of the scene
  _bar() {
    const bar = this.bar = Object.assign(document.createElement("div"), { className: "f3-bar" });
    bar.innerHTML = `<div class="seg" role="group" aria-label="Camera view">${Object.keys(VIEWS).map(v => `<button type="button" data-view="${v}" aria-pressed="false" title="${VIEW_HELP[v]}">${cap(v)}</button>`).join("")}</div>
      <div class="f3-toggles" role="group" aria-label="Show in the scene">${["zones", "paths", "labels"].map(k => `<label><input type="checkbox" data-show="${k}" checked>${cap(k)}</label>`).join("")}</div>`;
    bar.addEventListener("click", e => { const b = e.target.closest("[data-view]"); if (b) this.setView(b.dataset.view); });
    bar.addEventListener("change", e => { const k = e.target.dataset.show; if (!k) return; this.show[k] = e.target.checked; this._layers(); });
    this.host.append(bar);
  }
  _layers() { this.zoneMarks.visible = this.show.zones; this.paths.visible = this.show.paths; }
  _mark(v) { this.view = v; for (const b of this.bar.querySelectorAll("[data-view]")) b.setAttribute("aria-pressed", b.dataset.view === v); }

  // ----------------------------------------------------------------- build
  _build() {
    this._floor();
    this.zoneMarks = new THREE.Group(); this.paths = new THREE.Group(); this.routes = new THREE.Group(); this.scene.add(this.zoneMarks, this.paths); this.paths.add(this.routes);
    const edge = this.flat("accent", 0.6), edgeQuiet = this.flat("muted", 0.45), lane = this.flat("rail", 0.16), laneEdge = this.flat("rail", 0.85);
    for (const z of this.zones) {
      const phone = z.id === "phone", [x, y, w, h0] = z.r, h = h0 + (phone ? 0 : FRONT), cx = X(x + w / 2), cz = Z(y + h / 2);
      this.decal(this._rr(L(w) - 0.2, L(h) - 0.2, 0.35), this.mat("panel"), cx, TOP, cz);
      this.outline(L(w) - 0.2, L(h) - 0.2, 0.35, 0.05, phone ? edgeQuiet : edge, cx, cz, this.zoneMarks);
      this.label(`<b>${z.name}</b>`, "zone", new THREE.Vector3(X(x) + 0.3, TOP, Z(y + h) + 0.32), { anchor: "start" });   // under the front edge
      if (phone) { this._desk(z); continue; }
      // the walkway along the front, where people stand
      const lw = L(w) - 0.9, lz = Z(y + h) - 0.78;
      this.decal(this._rr(lw, 1.0, 0.12), lane, cx, TOP + 0.008, lz, this.paths);
      for (const dz of [-0.5, 0.5]) this.decal(this._rr(lw, 0.05, 0.02), laneEdge, cx, TOP + 0.012, lz + dz, this.paths);
      if (z.id === "office") this._room(z); else this._hall(z);
    }
    if (this.has("bike")) this._bikeLine();
    if (this.has("mould")) for (const id of ["M4", "M6"]) this._moulder(id);
    if (this.has("pumps")) this._pumps();
    if (this.has("tank")) this._tank();
    if (this.has("dock")) { this._dock(); this._stores(); }
    if (this.has("line2")) for (const id of ["ST-3", "ST-5"]) this._bench(id);
    if (this.has("office")) for (const id of ["SALES-DESK", "MD-DESK"]) this._officeDesk(id);
    // the ring where the latest decision happened; lines for approvals and picks go in `routes`
    this.ringMark = new THREE.Mesh(new THREE.TorusGeometry(1, 0.03, 8, 72), new THREE.MeshBasicMaterial({ color: this.c.wait.clone(), transparent: true }));
    this.ringMark.rotation.x = Math.PI / 2; this.ringMark.visible = false; this.scene.add(this.ringMark);
    this.bubble = this.label("", "bubble", new THREE.Vector3()); this.bubble.e.hidden = true; this.bubble.active = false;
    // Audrey: a small glass orb that floats beside the person she is talking to (she lives in their headset)
    const orb = this.orb = new THREE.Group(); orb.visible = false; this.scene.add(orb);
    this.orbCore = new THREE.Mesh(new THREE.SphereGeometry(0.17, 24, 16), new THREE.MeshStandardMaterial({ color: 0xffffff, emissive: this.c.accent.clone(), emissiveIntensity: 0.6 }));
    const shell = new THREE.Mesh(new THREE.SphereGeometry(0.3, 32, 20), new THREE.MeshPhysicalMaterial({ color: 0xdfeaf5, metalness: 0.05, roughness: 0.05, transmission: 0.6, transparent: true, opacity: 0.45, ior: 1.45 }));
    this.orbRing = new THREE.Mesh(new THREE.TorusGeometry(0.4, 0.02, 8, 48), new THREE.MeshStandardMaterial({ color: this.c.accent.clone(), emissive: this.c.accent.clone(), emissiveIntensity: 0.4 }));
    this.orbRing.rotation.x = Math.PI / 2.3; orb.add(this.orbCore, shell, this.orbRing);
  }
  get lampOn() { return this._lampOn || (this._lampOn = new THREE.MeshBasicMaterial({ color: 0xfff4dc })); }
  get glass() {
    if (!this._glass) { this._glass = new THREE.MeshStandardMaterial({ color: this.c.pop.clone(), transparent: true, opacity: 0.2, roughness: 0.1, metalness: 0.1, depthWrite: false }); this._glass.userData.key = "pop"; }
    return this._glass;
  }
  screenAt(w, h, x, y, z, parent, ry = 0) {
    const m = new THREE.Mesh(new THREE.PlaneGeometry(w, h), this._screen || (this._screen = this.flat("accent"))); m.position.set(x, y, z); m.rotation.y = ry; parent.add(m); return m;
  }
  // the building behind an area: columns, a roof beam, a low partition and a pipe rack
  _hall(z) {
    const [x, y, w] = z.r, x0 = X(x) + 0.3, x1 = X(x + w) - 0.3, zb = Z(y) + 0.22, len = x1 - x0, mid = (x0 + x1) / 2, g = this.at(0, 0);
    const n = Math.max(1, Math.round(len / 7));
    for (let i = 0; i <= n; i++) {
      const px = x0 + (len * i) / n;
      this.box(0.26, HALL, 0.26, "line", px, HALL / 2, zb, g); this.box(0.5, 0.06, 0.5, "line", px, 0.03, zb, g);
      this.box(0.08, 0.08, 0.95, "line", px, 3.28, zb + 0.5, g);                                          // rack bracket
    }
    this.box(len + 0.26, 0.3, 0.2, "line", mid, HALL - 0.15, zb, g);
    this.box(len - 0.26, 1.15, 0.06, "card", mid, 0.6, zb, g); this.box(len - 0.26, 0.06, 0.1, "line", mid, 1.2, zb, g);
    this.tube([[x0, 3.42, zb + 0.38], [x1, 3.42, zb + 0.38]], 0.1, "card", g); this.tube([[x0, 3.4, zb + 0.66], [x1, 3.4, zb + 0.66]], 0.075, "pop", g);
    this.box(len, 0.04, 0.26, "line", mid, 3.34, zb + 0.86, g, { shadow: false });                          // cable tray
    this.rackZ = zb + 0.38;
    if (z.id === "bike" || z.id === "line2") {
      this.box(len, 0.06, 0.06, "line", mid, 3.2, zb + 1.2, g, { shadow: false });                         // carrier rail
      const n = Math.max(3, Math.round(len / 4.5)), totes = [...Array(n)].map((_, i) => {
        const c = new THREE.Group(); this.cyl(0.015, 0.34, "line", 0, -0.17, 0, c, { seg: 6, shadow: false }); this.box(0.42, 0.26, 0.3, i % 2 ? "warm" : "pop", 0, -0.47, 0, c);
        c.position.set(x0, 3.2, zb + 1.2); g.add(c); return c; });
      this.ambient.push(t => totes.forEach((c, i) => { c.position.x = x0 + ((t * 0.7 + (i * len) / n) % len); c.rotation.z = Math.sin(t * 2 + i) * 0.04; }));
    }
  }
  // "on the phone": a console with screens for the supervisors who are away from the floor
  _desk(z) {
    const [x, y, w] = z.r, n = Math.max(1, Math.min(4, Math.floor((w - 60) / 142) + 1)), x0 = X(x + 30), g = this.at(x0 + ((n - 1) * 3.55) / 2, Z(y + 14));
    this.box(n * 3.55 - 0.9, 0.06, 0.5, "card", 0, 0.74, 0, g);
    for (const lx of [-(n * 3.55 - 1.2) / 2, (n * 3.55 - 1.2) / 2]) this.box(0.08, 0.72, 0.44, "line", lx, 0.36, 0, g);
    for (let i = 0; i < n; i++) { const mx = (i - (n - 1) / 2) * 3.55; this.box(0.72, 0.46, 0.05, "tyre", mx, 1.12, -0.05, g); this.screenAt(0.64, 0.38, mx, 1.12, -0.02, g); this.cyl(0.03, 0.2, "line", mx, 0.86, -0.08, g); }
  }
  // Line 1: a roller conveyor through five stations, each with a gantry, a light bar, a tool on a balancer and an andon lamp
  _bikeLine() {
    const a0 = BOX["L1-S1"], a1 = BOX["L1-S5"], x0 = X(a0[0]) - 0.15, x1 = X(a1[0] + a1[2]) + 0.15, len = x1 - x0, mid = (x0 + x1) / 2;
    const cz = Z(a0[1] + a0[3] / 2) - 0.2, zb = cz - 1.3, g = this.at(0, 0);
    this.box(len, 0.14, 1.5, "line", mid, 0.5, cz, g);
    for (const s of [-0.78, 0.78]) this.box(len, 0.2, 0.07, "card", mid, 0.62, cz + s, g);
    const n = Math.floor(len / 0.42), rollers = new THREE.InstancedMesh(new THREE.CylinderGeometry(0.06, 0.06, 1.44, 10), this.mat("card"), n), m4 = new THREE.Matrix4(), q = new THREE.Quaternion().setFromEuler(new THREE.Euler(Math.PI / 2, 0, 0));
    for (let i = 0; i < n; i++) rollers.setMatrixAt(i, m4.compose(new THREE.Vector3(x0 + 0.25 + i * 0.42, 0.6, cz), q, new THREE.Vector3(1, 1, 1)));
    rollers.receiveShadow = true; g.add(rollers);
    for (let px = x0 + 0.3; px < x1; px += 2.3) for (const s of [-0.65, 0.65]) this.box(0.1, 0.45, 0.1, "line", px, 0.225, cz + s, g);
    for (let i = 1; i <= 5; i++) {
      const id = `L1-S${i}`, [x, , w] = BOX[id], cx = X(x + w / 2);
      for (const s of [-2.1, 2.1]) { this.box(0.14, 2.95, 0.14, "line", cx + s, 1.475, zb, g); this.box(0.1, 0.1, 1.35, "line", cx + s * 0.57, 2.9, zb + 0.68, g); }
      this.box(4.34, 0.16, 0.16, "line", cx, 2.9, zb, g);
      this.box(2.5, 0.06, 0.2, "", cx, 2.84, zb + 1.3, g, { mat: this.lampOn, shadow: false });             // light bar
      this.box(0.95, 0.36, 0.04, "pop", cx - 1.45, 2.9, zb + 0.1, g);                                      // station plate
      this.tube([[cx + 1.2, 2.86, zb + 1.3], [cx + 1.2, 2.25, zb + 1.3]], 0.014, "tyre", g, { shadow: false });
      this.box(0.12, 0.32, 0.12, "warm", cx + 1.2, 2.1, zb + 1.3, g);                                       // tool on its balancer
      this.cyl(0.025, 0.3, "line", cx + 2.1, 3.1, zb, g); const lamp = this.cyl(0.09, 0.26, "line", cx + 2.1, 3.36, zb, g, { own: true });
      if (i < 5) { this.box(0.8, 1.0, 0.5, "card", cx + 2.85, 0.5, zb, g); for (const dy of [0.3, 0.55, 0.8]) this.box(0.66, 0.035, 0.02, "line", cx + 2.85, dy, zb + 0.26, g, { shadow: false }); }
      const bench = this.box(3.0, 0.06, 0.9, "line", cx, 0.69, cz, g);                                       // the fixture the motorcycle rides on
      const strip = this.box(L(w) * 0.82, 0.08, 0.05, "line", cx, 0.6, cz + 0.84, g, { own: true, shadow: false });
      const { bike, body } = this._motorcycle(); bike.scale.setScalar(1.7); bike.position.set(cx, 0.72 + 0.46 * 1.7, cz); g.add(bike);
      this.assets[id] = { at: [cx, cz], homeX: cx, bench, strip, lamp, bike, body, tag: this.label("", "asset", new THREE.Vector3(cx, TOP + 3.75, zb)) };
    }
  }
  // an injection moulding machine: clamp unit behind a guard, barrel with heater bands, hopper, panel, lamp, lock points
  _moulder(id) {
    const [x, y, w, h] = BOX[id], g = this.at(X(x + w / 2), Z(y + h / 2) - 0.4);
    this.box(5.6, 0.85, 1.5, "line", 0, 0.425, 0, g); this.box(5.7, 0.08, 1.6, "card", 0, 0.89, 0, g);
    const platens = [-2.45, -1.55, -0.35].map(px => this.box(0.22, 1.25, 1.3, px === -1.55 ? "card" : "line", px, 1.55, 0, g));        // platens
    for (const [ty, tz] of [[1.1, -0.5], [1.1, 0.5], [2.0, -0.5], [2.0, 0.5]]) this.cyl(0.05, 2.3, "card", -1.4, ty, tz, g, { axis: "x", seg: 10 });
    const halves = [-1.32, -0.6].map(px => this.box(0.26, 0.7, 0.8, "pop", px, 1.55, 0, g));                                           // the mould halves
    this.cyl(0.28, 0.5, "line", -2.8, 1.55, 0, g, { axis: "x" });
    this.box(2.5, 1.45, 1.62, "", -1.4, 1.66, 0, g, { mat: this.glass, shadow: false }); this.box(2.56, 0.07, 1.68, "card", -1.4, 2.42, 0, g);
    this.cyl(0.17, 1.6, "card", 0.6, 1.55, 0, g, { axis: "x" });
    for (const bx of [0.15, 0.55, 0.95]) this.cyl(0.215, 0.16, "warm", bx, 1.55, 0, g, { axis: "x" });                                // heater bands
    this.box(1.2, 0.95, 1.1, "card", 2.0, 1.4, 0, g); this.cyl(0.3, 0.5, "line", 2.8, 1.45, 0, g, { axis: "x" });
    this.cyl(0.1, 0.6, "pop", 1.25, 2.17, 0, g, { r2: 0.42 }); this.cyl(0.44, 0.06, "line", 1.25, 2.5, 0, g);                         // hopper
    this.box(0.5, 1.3, 0.28, "card", 1.9, 0.65, 1.02, g); this.box(0.46, 0.34, 0.04, "tyre", 1.9, 1.05, 1.15, g); this.screenAt(0.4, 0.28, 1.9, 1.05, 1.175, g);
    this.cyl(0.03, 0.7, "line", 2.5, 2.2, -0.4, g, { seg: 8 }); const lamp = this.cyl(0.11, 0.32, "line", 2.5, 2.7, -0.4, g, { own: true });
    const locks = [0, 1, 2].map(i => {
      const m = this.box(0.2, 0.2, 0.08, "line", -1.9 + i * 1.3, 0.5, 0.8, g, { own: true });
      const sh = new THREE.Mesh(new THREE.TorusGeometry(0.07, 0.022, 8, 16, Math.PI), m.material); sh.position.y = 0.1; m.add(sh); return m;
    });
    const part = this.box(0.2, 0.14, 0.2, "warm", -0.95, 1.2, 0.5, g); part.visible = false;
    this.ambient.push(t => { const a = this.assets[id], ph = ((t * 1.5) / (Math.PI * 2)) % 1, on = a?.running && ph > 0.25 && ph < 0.6; part.visible = !!on;
      if (on) { const k = (ph - 0.25) / 0.35; part.position.set(-0.95, 1.25 - k * k * 0.75, 0.5 + k * 0.5); part.rotation.x = k * 3; } });
    this.box(0.6, 0.5, 0.6, "pop", 2.75, 0.25, 1.0, g);                                                                               // finished parts
    const fence = new THREE.Group(); fence.visible = false; g.add(fence);
    this.rail([[-3.15, -1.2], [3.15, -1.2], [3.15, 1.5], [-3.15, 1.5], [-3.15, -1.2]], fence, 1, "warn");
    this.assets[id] = { at: [g.position.x, g.position.z], moving: [[platens[1], -1.55], [halves[0], -1.32]], lamp, locks, fence, tag: this.label("", "asset", new THREE.Vector3(g.position.x, TOP + 3.3, g.position.z)) };
  }
  // ten pump sets in two rows, each on a baseplate with its riser and valve into the row's header pipe
  _pumps() {
    const rows = {};
    for (let i = 1; i <= 10; i++) {
      const id = `P${i}`, [x, y, w] = BOX[id], cx = X(x + w / 2), cz = Z(y + w / 2), g = this.at(cx, cz);
      const disc = this.cyl(1.0, 0.03, "panel", 0, 0.015, 0, g, { own: true, shadow: false, seg: 32 });
      this.box(1.5, 0.1, 0.62, "line", 0, 0.08, 0, g); this.box(0.5, 0.1, 0.5, "line", 0.32, 0.17, 0, g);
      this.cyl(0.27, 0.72, "card", 0.32, 0.47, 0, g, { axis: "x" });
      for (const fx of [0.12, 0.32, 0.52]) this.cyl(0.29, 0.05, "line", fx, 0.47, 0, g, { axis: "x" });
      this.cyl(0.25, 0.1, "line", 0.73, 0.47, 0, g, { axis: "x" });
      const fan = new THREE.Group(); fan.position.set(0.8, 0.47, 0); g.add(fan);
      for (const r of [0, Math.PI / 3, (2 * Math.PI) / 3]) this.box(0.025, 0.44, 0.07, "rail", 0, 0, 0, fan, { shadow: false }).rotation.x = r;
      this.ambient.push((t, dt) => { const a = this.assets[id]; if (a?.spin) fan.rotation.x += dt * (a.alarm ? 5 : 9);
        g.position.x = cx + (a?.alarm ? Math.sin(t * 38) * 0.018 : 0); });
      this.box(0.24, 0.3, 0.3, "rail", -0.16, 0.42, 0, g);                                                  // coupling guard
      this.cyl(0.34, 0.24, "pop", -0.46, 0.47, 0, g, { axis: "x", seg: 24 });
      this.cyl(0.13, 0.3, "card", -0.72, 0.47, 0, g, { axis: "x" }); this.cyl(0.19, 0.05, "line", -0.88, 0.47, 0, g, { axis: "x" });
      this.tube([[-0.46, 0.75, 0], [-0.46, 1.9, 0], [-0.46, 1.9, -0.85]], 0.08, "card", g);
      this.box(0.2, 0.16, 0.2, "line", -0.46, 1.15, 0, g); this.ring(0.14, 0.024, "warm", -0.46, 1.15, 0.14, g, { flat: false, seg: 20 });
      (rows[cz] = rows[cz] || []).push(cx);
      this.assets[id] = { at: [cx, cz], disc, tag: this.label("", "asset small", new THREE.Vector3(cx, TOP + 2.35, cz)) };
    }
    const g = this.at(0, 0);
    for (const [cz, xs] of Object.entries(rows)) {
      const z = +cz - 0.85, x0 = Math.min(...xs) - 1.35, x1 = Math.max(...xs) + 0.5;
      this.tube([[x1, 1.9, z], [x0, 1.9, z], [x0, 3.42, z], [x0, 3.42, this.rackZ]], 0.12, "card", g);
      for (const px of [x1, (x0 + x1) / 2]) this.cyl(0.05, 1.8, "line", px, 0.9, z, g, { seg: 8 });
      this.cyl(0.16, 0.06, "line", x1, 1.9, z, g, { axis: "x" });
    }
  }
  // the effluent tank: banded shell, roof with a manhole and handrail, caged ladder, blower, outlet and a gas detector post
  _tank() {
    const [x, y, w, h] = BOX["TANK-2"], g = this.at(X(x + w / 2), Z(y + h / 2));
    const ring = this.cyl(2.0, 0.03, "panel", 0, 0.015, 0, g, { own: true, shadow: false, seg: 40 });
    this.cyl(1.5, 0.14, "line", 0, 0.07, 0, g, { seg: 36 }); this.cyl(1.45, 2.3, "card", 0, 1.2, 0, g, { seg: 40 });
    for (const by of [0.7, 1.4, 2.1]) this.ring(1.46, 0.035, "line", 0, by, 0, g, { seg: 48 });
    this.cyl(1.45, 0.32, "card", 0, 2.51, 0, g, { r2: 0.4, seg: 40 });
    this.cyl(0.36, 0.16, "line", 0.45, 2.62, 0.35, g); this.cyl(0.3, 0.04, "pop", 0.45, 2.72, 0.35, g);
    this.tube([[-0.5, 2.55, -0.3], [-0.5, 3.0, -0.3], [-0.72, 3.0, -0.3]], 0.06, "card", g);
    this.ring(1.42, 0.028, "rail", 0, 3.2, 0, g, { seg: 48 }); this.ring(1.42, 0.022, "rail", 0, 2.8, 0, g, { seg: 48, shadow: false });
    for (let k = 0; k < 10; k++) { const a = (k / 10) * Math.PI * 2 + 0.3; this.cyl(0.026, 0.86, "rail", Math.cos(a) * 1.42, 2.78, Math.sin(a) * 1.42, g, { seg: 8 }); }
    for (const s of [-0.25, 0.25]) this.tube([[s, 0, 1.52], [s, 3.25, 1.52]], 0.03, "rail", g);
    for (let k = 0; k < 9; k++) this.box(0.5, 0.035, 0.035, "rail", 0, 0.3 + k * 0.34, 1.52, g, { shadow: false });
    for (const hy of [1.5, 2.1, 2.7]) this.ring(0.34, 0.02, "rail", 0, hy, 1.52, g, { arc: Math.PI, seg: 16, shadow: false });
    this.cyl(0.035, 1.6, "pop", 1.06, 1.25, 1.06, g, { seg: 8 });                                            // level gauge
    this.tube([[1.25, 0.4, -0.6], [1.95, 0.4, -0.6], [1.95, 0.4, -1.75]], 0.1, "card", g);
    this.cyl(0.02, 0.24, "line", 1.95, 0.56, -1.1, g, { seg: 6 }); this.ring(0.15, 0.025, "warm", 1.95, 0.68, -1.1, g, { seg: 20 });
    this.box(0.9, 0.1, 0.55, "line", -2.25, 0.05, 0.5, g); this.cyl(0.2, 0.46, "card", -2.42, 0.32, 0.5, g, { axis: "x" }); this.box(0.34, 0.44, 0.44, "pop", -2.0, 0.32, 0.5, g);   // blower
    this.tube([[-2.0, 0.54, 0.5], [-2.0, 1.0, 0.5], [-1.4, 1.0, 0.5]], 0.07, "card", g);
    this.cyl(0.03, 1.3, "line", -1.25, 0.65, 1.85, g, { seg: 8 }); this.box(0.22, 0.28, 0.1, "rail", -1.25, 1.35, 1.85, g);          // gas detector
    this.box(0.3, 0.3, 0.3, "line", -0.1, 2.72, -0.7, g); const stir = new THREE.Group(); stir.position.set(-0.1, 2.92, -0.7); g.add(stir);
    this.box(0.9, 0.05, 0.09, "rail", 0, 0, 0, stir, { shadow: false }); this.box(0.09, 0.05, 0.9, "rail", 0, 0, 0, stir, { shadow: false });
    const blow = new THREE.Group(); blow.position.set(-2.68, 0.32, 0.5); g.add(blow);
    for (const r of [0, Math.PI / 2]) this.box(0.025, 0.34, 0.06, "rail", 0, 0, 0, blow, { shadow: false }).rotation.x = r;
    this.ambient.push((t, dt) => { if (!this.assets["TANK-2"].still) { stir.rotation.y += dt * 1.6; blow.rotation.x += dt * 8; } });
    this.assets["TANK-2"] = { at: [g.position.x, g.position.z], ring, tag: this.label("", "asset", new THREE.Vector3(g.position.x, TOP + 3.9, g.position.z)) };
  }
  // the dock: a supplier truck, the delivery on pallets and a forklift
  _dock() {
    const [x, y, w, h] = BOX["DOCK-1"], g = this.at(X(x + w / 2), Z(y + h / 2)), tz = -0.5;
    const ring = this.decal(this._rr(5.6, 3.0, 0.2), this.mat("panel", true), 0, 0.012, 0, g);
    this.box(4.9, 0.14, 1.0, "line", 0.1, 0.55, tz, g);
    this.box(3.5, 1.7, 1.6, "card", -0.6, 1.5, tz, g);
    for (const rx of [-2.0, -1.3, -0.6, 0.1, 0.8]) this.box(0.05, 1.72, 1.63, "panel", rx, 1.5, tz, g, { shadow: false });
    this.box(0.06, 1.7, 1.5, "line", -2.37, 1.5, tz, g);
    this.box(1.15, 1.25, 1.55, "pop", 1.95, 1.2, tz, g); this.box(0.9, 0.22, 1.4, "pop", 1.85, 1.93, tz, g);
    this.box(0.04, 0.5, 1.3, "tyre", 2.54, 1.5, tz, g, { shadow: false }); this.box(0.6, 0.45, 1.57, "tyre", 2.08, 1.5, tz, g, { shadow: false });
    this.box(0.12, 0.22, 1.6, "line", 2.58, 0.55, tz, g);
    for (const s of [-0.55, 0.55]) this.box(0.03, 0.1, 0.22, "", 2.65, 0.78, tz + s, g, { mat: this.lampOn, shadow: false });
    for (const wx of [-1.9, -1.15, 1.75]) { this.cyl(0.36, 1.66, "tyre", wx, 0.36, tz, g, { axis: "z", seg: 24 }); this.cyl(0.16, 1.7, "card", wx, 0.36, tz, g, { axis: "z" }); }
    this.box(2.0, 0.12, 0.72, "line", -1.5, 0.06, 0.95, g);                                                 // pallet
    const crates = [0, 1, 2, 3, 4, 5].map(k => this.box(0.5, 0.42, 0.5, k % 2 ? "card" : "pop", -2.1 + (k % 3) * 0.6, 0.33 + Math.floor(k / 3) * 0.43, 0.95, g));
    const f = new THREE.Group(); f.position.set(1.35, 0, 0.95); g.add(f);                                     // forklift, forks towards the pallet
    this.box(0.9, 0.5, 0.7, "rail", 0, 0.45, 0, f); this.box(0.3, 0.62, 0.72, "line", 0.5, 0.5, 0, f); this.box(0.3, 0.1, 0.4, "tyre", 0.1, 0.76, 0, f);
    for (const [px, pz] of [[-0.4, -0.3], [-0.4, 0.3], [0.4, -0.3], [0.4, 0.3]]) this.cyl(0.025, 0.8, "line", px, 1.1, pz, f, { seg: 6 });
    this.box(0.9, 0.04, 0.68, "line", 0, 1.5, 0, f);
    { const d = new THREE.Group(); d.position.set(0.12, 0.8, 0); f.add(d);                                  // the driver, seated
      const vest = new THREE.Mesh(new THREE.CapsuleGeometry(0.15, 0.2, 4, 10), this.mat("wait")); vest.position.y = 0.2; vest.castShadow = true; d.add(vest);
      const head = new THREE.Mesh(new THREE.SphereGeometry(0.12, 12, 10), this.mat("card")); head.position.y = 0.5; d.add(head);
      const hat = new THREE.Mesh(new THREE.SphereGeometry(0.14, 12, 6, 0, Math.PI * 2, 0, Math.PI / 2), this.mat("rail")); hat.position.y = 0.52; d.add(hat); }
    for (const s of [-0.24, 0.24]) { this.box(0.06, 1.55, 0.06, "line", -0.52, 0.82, s, f); this.box(0.7, 0.04, 0.1, "line", -0.9, 0.1, s * 0.85, f); }
    for (const wx of [-0.3, 0.32]) this.cyl(0.17, 0.76, "tyre", wx, 0.17, 0, f, { axis: "z" });
    const load = this.box(0.46, 0.4, 0.46, "pop", -0.9, 0.34, 0, f); load.visible = false;
    let trip = 0;
    this.ambient.push((t, dt) => {
      if (!this.assets["DOCK-1"].hold) trip += dt;
      const leg = 7, ph = (trip % (leg * 2)) / leg, out = ph < 1, k = out ? ph : ph - 1;      // out to stores with a crate, back empty
      const e = Math.min(1, Math.max(0, (k - 0.12) / 0.76)), ease = e * e * (3 - 2 * e);
      f.position.x = 1.35 + (out ? ease : 1 - ease) * 3.4; load.visible = out && k > 0.06 && k < 0.94;
      load.position.y = 0.34 + (out && k > 0.88 ? (k - 0.88) * 6 : 0);
    });
    this.assets["DOCK-1"] = { at: [g.position.x, g.position.z], ring, crates, tag: this.label("", "asset", new THREE.Vector3(g.position.x, TOP + 3.1, g.position.z)) };
  }
  // stores: pallet racking with stock on three levels
  _stores() {
    const [x, y, w, h] = BOX.STORES, g = this.at(X(x + w / 2), Z(y + h / 2));
    for (const ux of [-1.7, 0, 1.7]) for (const uz of [-0.45, 0.45]) this.box(0.08, 2.5, 0.08, "pop", ux, 1.25, uz, g);
    [0.25, 1.0, 1.75].forEach((lv, r) => {
      for (const uz of [-0.45, 0.45]) this.box(3.4, 0.09, 0.06, "rail", 0, lv, uz, g);
      this.box(3.4, 0.03, 0.9, "line", 0, lv + 0.05, 0, g, { shadow: false });
      for (let k = 0; k < 5; k++) { const bh = 0.34 + ((k * 7 + r * 3) % 4) * 0.06; this.box(0.52, bh, 0.62, ["card", "panel", "warm", "card", "line"][(k + r * 2) % 5], -1.32 + k * 0.66, lv + 0.07 + bh / 2, 0, g); }
    });
    this.assets.STORES = { tag: this.label("", "asset", new THREE.Vector3(g.position.x, TOP + 3.0, g.position.z)) };
  }
  // an assembly bench on line 2: worktop, back panel with a shelf of small bins, light, screen, and the parts bin that runs low
  _bench(id) {
    const [x, y, w, h] = BOX[id], cx = X(x + w / 2), cz = Z(y + h / 2), g = this.at(cx, cz);
    for (const lx of [-1.65, 1.65]) for (const lz of [-0.55, 0.55]) this.box(0.08, 0.82, 0.08, "line", lx, 0.41, lz, g);
    this.box(3.5, 0.08, 1.3, "card", 0, 0.86, 0, g); this.box(3.3, 0.05, 1.1, "line", 0, 0.3, 0, g, { shadow: false });
    for (const lx of [-1.7, 1.7]) this.box(0.07, 1.4, 0.07, "line", lx, 1.6, -0.6, g);
    this.box(3.4, 0.9, 0.04, "panel", 0, 1.5, -0.62, g); this.box(3.4, 0.05, 0.34, "line", 0, 1.55, -0.45, g);
    for (let k = 0; k < 4; k++) this.box(0.4, 0.22, 0.28, k % 2 ? "warm" : "pop", -1.3 + k * 0.5, 1.69, -0.45, g);
    this.box(3.4, 0.06, 0.07, "line", 0, 2.3, -0.6, g); for (const lx of [-1.3, 1.3]) this.box(0.05, 0.05, 0.4, "line", lx, 2.3, -0.42, g);
    this.box(2.8, 0.05, 0.18, "", 0, 2.27, -0.22, g, { mat: this.lampOn, shadow: false });
    this.box(0.6, 0.3, 0.4, "line", -0.55, 1.05, 0.1, g); this.cyl(0.12, 0.2, "card", -0.55, 1.3, 0.1, g);                           // the unit being built
    this.box(0.5, 0.34, 0.04, "tyre", -1.3, 1.22, -0.2, g); this.screenAt(0.44, 0.28, -1.3, 1.22, -0.175, g); this.cyl(0.025, 0.2, "line", -1.3, 1.0, -0.24, g, { seg: 6 });
    for (const lx of [0.5, 1.5]) for (const lz of [-0.45, 0.45]) this.box(0.05, 1.15, 0.05, "line", lx, 1.47, lz, g);                // the bin's flow rack
    const bin = this.box(0.9, 1, 0.8, "ok", cx + 1.0, TOP + 0.9 + 0.3, cz, null, { own: true });
    this.assets[id] = { at: [cx, cz], bin, tag: this.label("", "asset", new THREE.Vector3(cx, TOP + 3.0, cz)) };
  }
  // the office: a partition with a glazed top behind the desks, a column at each end, ceiling lights and the order board
  _room(z) {
    const [x, y, w] = z.r, x0 = X(x) + 0.3, x1 = X(x + w) - 0.3, zb = Z(y) + 0.22, len = x1 - x0, mid = (x0 + x1) / 2, g = this.at(0, 0);
    for (const px of [x0, x1]) this.box(0.26, 3.0, 0.26, "line", px, 1.5, zb, g);
    this.box(len, 1.1, 0.08, "card", mid, 0.55, zb, g); this.box(len, 0.06, 0.14, "line", mid, 1.12, zb, g);
    this.box(len, 1.3, 0.04, "", mid, 1.8, zb, g, { mat: this.glass, shadow: false });
    for (let i = 1; i < 6; i++) this.box(0.05, 1.3, 0.06, "line", x0 + (len * i) / 6, 1.8, zb, g, { shadow: false });   // glazing bars
    this.box(len + 0.26, 0.12, 0.2, "line", mid, 2.5, zb, g);
    for (const lx of [mid - len / 4, mid + len / 4]) { this.box(2.6, 0.05, 0.3, "", lx, 2.95, zb + 2.0, g, { mat: this.lampOn, shadow: false });   // ceiling lights
      for (const s of [-1.1, 1.1]) this.cyl(0.012, 0.5, "line", lx + s, 3.2, zb + 2.0, g, { seg: 6, shadow: false }); }
    // the order board between the desks: a wall screen on a stand
    this.box(2.5, 1.35, 0.08, "tyre", mid, 1.75, zb + 0.15, g); this.screenAt(2.36, 1.21, mid, 1.75, zb + 0.195, g);
    for (let r = 0; r < 4; r++) this.box(1.6 - (r % 2) * 0.5, 0.06, 0.01, "", mid - 0.3 - (r % 2) * 0.25, 2.12 - r * 0.24, zb + 0.2, g, { mat: this.flat("panel", 0.7), shadow: false });
    this.box(0.12, 1.1, 0.12, "line", mid, 0.55, zb + 0.15, g); this.box(0.9, 0.05, 0.5, "line", mid, 0.025, zb + 0.25, g);
  }
  // a desk at the office: worktop, legs, a screen (two at the sales desk), keyboard, phone, chair, and a status strip on the front edge
  _officeDesk(id) {
    const [x, y, w, h] = BOX[id], cx = X(x + w / 2), cz = Z(y + h / 2), g = this.at(cx, cz), md = id === "MD-DESK", dw = md ? 2.2 : 1.9;
    this.box(dw, 0.06, 0.9, md ? "warm" : "card", 0, 0.75, 0, g);
    for (const lx of [-(dw / 2 - 0.08), dw / 2 - 0.08]) this.box(0.06, 0.72, 0.8, "line", lx, 0.36, 0, g);
    this.box(dw - 0.2, 0.4, 0.03, "line", 0, 0.5, -0.38, g, { shadow: false });                                      // modesty panel
    const screens = md ? [0] : [-0.38, 0.38];
    for (const sx of screens) { this.box(0.7, 0.42, 0.04, "tyre", sx, 1.13, -0.2, g); this.screenAt(0.64, 0.36, sx, 1.13, -0.177, g); this.cyl(0.025, 0.18, "line", sx, 0.87, -0.22, g, { seg: 6 }); }
    this.box(0.5, 0.02, 0.16, "line", 0, 0.79, 0.12, g, { shadow: false });                                          // keyboard
    this.box(0.16, 0.05, 0.2, "pop", dw / 2 - 0.3, 0.8, 0.05, g);                                                      // desk phone
    if (md) this.box(0.34, 0.03, 0.24, "panel", -0.7, 0.79, 0.1, g, { shadow: false });                              // papers
    const chair = new THREE.Group(); chair.position.set(-dw / 2 + 0.15, 0, 0.95); chair.rotation.y = 0.7; g.add(chair);   // chair, pushed aside
    this.cyl(0.03, 0.42, "line", 0, 0.24, 0, chair, { seg: 8 }); this.box(0.5, 0.08, 0.48, "line", 0, 0.48, 0, chair); this.box(0.5, 0.55, 0.06, "line", 0, 0.8, 0.24, chair);
    for (let k = 0; k < 5; k++) { const a = (k / 5) * Math.PI * 2; this.box(0.3, 0.03, 0.04, "line", Math.cos(a) * 0.15, 0.04, Math.sin(a) * 0.15, chair, { shadow: false }).rotation.y = -a; }
    const strip = this.box(dw * 0.9, 0.05, 0.04, "line", 0, 0.7, 0.46, g, { own: true, shadow: false });
    this.assets[id] = { at: [cx, cz], strip, tag: this.label("", "asset", new THREE.Vector3(cx, TOP + 2.1, cz)) };
  }
  // a commuter motorcycle, side-on along x: wheels, fork, engine, tank, seat, exhaust
  _motorcycle() {
    const bike = new THREE.Group(), fr = this.mat("tyre"), paintwork = this.mat("pop", true);
    const rod = (a, b, r = 0.045, mat = fr) => { const va = new THREE.Vector3(...a), vb = new THREE.Vector3(...b), m = new THREE.Mesh(new THREE.CylinderGeometry(r, r, va.distanceTo(vb), 8), mat);
      m.position.copy(va.clone().add(vb).multiplyScalar(0.5)); m.quaternion.setFromUnitVectors(UP, vb.clone().sub(va).normalize()); m.castShadow = true; bike.add(m); return m; };
    for (const bx of [-0.78, 0.78]) {
      const tyre = new THREE.Mesh(new THREE.TorusGeometry(0.36, 0.1, 10, 28), fr); tyre.position.x = bx; tyre.castShadow = true; bike.add(tyre);
      this.cyl(0.1, 0.16, "card", bx, 0, 0, bike, { axis: "z", seg: 12 });
    }
    rod([0.78, 0, 0.08], [0.5, 0.78, 0.08], 0.04, this.mat("card")); rod([0.78, 0, -0.08], [0.5, 0.78, -0.08], 0.04, this.mat("card"));   // front fork
    rod([0.46, 0.86, -0.32], [0.46, 0.86, 0.32], 0.035);                                              // handlebar
    rod([-0.78, 0, 0.1], [-0.1, 0.12, 0.1], 0.04); rod([-0.78, 0, -0.1], [-0.1, 0.12, -0.1], 0.04);   // swing arm
    rod([0.5, 0.74, 0], [-0.05, 0.12, 0], 0.05);                                                       // down tube
    rod([-0.2, 0.05, 0.2], [-0.95, 0.22, 0.2], 0.06, this.mat("card"));                                // exhaust
    this.box(0.46, 0.36, 0.3, "line", 0.02, 0.24, 0, bike);                                            // engine
    const p = { mat: paintwork };
    this.box(0.5, 0.22, 0.36, "", 0.18, 0.62, 0, bike, p);                                             // fuel tank
    this.box(0.62, 0.1, 0.28, "tyre", -0.38, 0.58, 0, bike);                                           // seat
    this.box(0.42, 0.05, 0.22, "", -0.82, 0.46, 0, bike, p);                                           // rear fender
    this.box(0.3, 0.05, 0.2, "", 0.78, 0.5, 0, bike, p);                                               // front fender
    this.cyl(0.09, 0.08, "card", 0.6, 0.78, 0, bike, { axis: "x", seg: 12 });                          // headlamp
    return { bike, body: { material: paintwork } };
  }
  // a worker: legs and arms on pivots (so they can walk and work), a vest in their status colour, a hard hat
  _person() {
    const g = new THREE.Group(), body = this.mat("wait", true), put = (geo, mat, x, y, z, parent = g) => { const m = new THREE.Mesh(geo, mat); m.position.set(x, y, z); m.castShadow = true; parent.add(m); return m; };
    const limb = (x, y) => { const pivot = new THREE.Group(); pivot.position.set(x, y, 0); g.add(pivot); return pivot; };
    const legs = [-0.11, 0.11].map(sx => { const l = limb(sx, 0.64); this.box(0.15, 0.64, 0.17, "line", 0, -0.32, 0, l); return l; });
    put(new THREE.CapsuleGeometry(0.2, 0.34, 6, 14), body, 0, 0.98, 0).scale.z = 0.78;
    const arms = [-0.28, 0.28].map(sx => { const a = limb(sx, 1.17); a.rotation.z = sx * 0.3; put(new THREE.CapsuleGeometry(0.065, 0.36, 4, 8), body, 0, -0.22, 0, a); return a; });
    put(new THREE.SphereGeometry(0.16, 16, 12), this.mat("card"), 0, 1.38, 0);
    put(new THREE.SphereGeometry(0.185, 16, 8, 0, Math.PI * 2, 0, Math.PI / 2), this.mat("rail"), 0, 1.41, 0);
    this.cyl(0.21, 0.025, "rail", 0, 1.415, 0.03, g, { shadow: false });
    const halo = new THREE.Mesh(new THREE.TorusGeometry(0.55, 0.05, 6, 32), new THREE.MeshBasicMaterial({ color: this.c.warn.clone(), transparent: true }));
    halo.rotation.x = Math.PI / 2; halo.position.y = 0.05; halo.visible = false; halo.material.userData.key = "warn"; g.add(halo);
    this.scene.add(g); return { g, body, halo, legs, arms, phase: this.people.size * 1.7 };
  }
  // Where a person works, from their latest entry: the lock they are fitting, the panel, the end of the bike,
  // the truck's door, the foot of the ladder. Returns the spot and what they face, or null for their usual place.
  _workSpot(state, id, e) {
    const st = state.people[id]?.station, place = (e && this.assets[e.location] ? e.location : null) || (this.assets[st] ? st : null), a = place && this.assets[place];
    if (!a?.at) return null;
    const [gx, gz] = a.at, k = e?.kind || "", spot = (x, z, lx = x, lz = z - 2) => ({ x: gx + x, z: gz + z, lx: gx + lx, lz: gz + lz });
    if (place === "SALES-DESK" || place === "MD-DESK") return spot(0.15, 0.85, 0.15, -0.2);   // at the desk, facing the screen
    if (place.startsWith("M")) {
      const said = String(e?.fields?.energy_point || "").toLowerCase(), list = state.plant.machines[place].lockout_list;
      const i = said ? list.findIndex(p => p.name.includes(said) || p.aliases?.some(al => al.toLowerCase() === said) || p.id === said) : -1;
      if ((k === "record_lock" || k === "remove_lock") && i >= 0) return spot(-1.9 + i * 1.3, 1.22);
      if (k === "verify_zero_energy" || k === "request_restart") return spot(1.9, 1.62);
      return null;
    }
    if (place.startsWith("L1-")) {                     // at the bike: front end for front-end steps, rear otherwise
      const step = String(e?.fields?.step || "").toLowerCase();
      if (k === "release_bike") return spot(0, 1.75, 2.5, 1.75);
      return spot(k === "record_step" ? (step.includes("front") ? 0.95 : -0.85) : 0.1, 1.22);
    }
    if (place === "TANK-2") return k === "request_confined_entry" || k === "confined_exit" ? spot(0, 2.05) : null;
    if (place === "DOCK-1") return k === "record_goods_receipt" ? spot(-1.5, 1.62) : null;
    if (place.startsWith("ST-")) return e && e.speaker === id && k === "confirm_line_delivery" ? spot(1.0, 1.15) : spot(-0.5, 1.05);
    return null;
  }
  // world point of a person's head (null when they are not in this scene)
  head(id, up = 1.6) { const p = this.people.get(id); return p && p.shown && p.g.visible ? new THREE.Vector3(p.pos.x, p.pos.y + up, p.pos.z) : null; }
  screen(v) {
    if (!v) return null; const q = v.clone().project(this.cam); if (q.z > 1 || Math.abs(q.x) > 1.1 || Math.abs(q.y) > 1.1) return null;
    return { x: (q.x * 0.5 + 0.5) * this.host.clientWidth, y: (-q.y * 0.5 + 0.5) * this.host.clientHeight };
  }
  // put Audrey's orb by a person; `talking` makes it glow and spin
  setAudrey(id, talking) { this.orbWho = id; this.orbTalking = !!talking; }
  orbPoint() { return this.orb.visible ? this.orb.position.clone().add(new THREE.Vector3(0, 0.35, 0)) : null; }
  _recolor() {
    this.scene.background = this.c.bg; this._gridColors();
    this.scene.traverse(o => { const k = o.material?.userData?.key; if (k && this.c[k]) o.material.color.copy(this.c[k]); });
    for (const m of [this.orbCore?.material, this.orbRing?.material]) if (m) m.emissive.copy(this.c.accent);
    this.orbRing?.material.color.copy(this.c.accent);
    if (this.state) this.update(this.state);
  }

  // ----------------------------------------------------------- state -> view
  update(state) {
    this.state = state; const P = state.plant, top = TOP;
    const sts = this.has("bike") ? bikeStations(state) : [], was = Object.fromEntries(sts.map(st => [st.id, this.assets[st.id].serial]));
    sts.forEach((st, i) => {
      const a = this.assets[st.id], t = STATION_TONE[st.status];
      if (st.serial && st.serial !== a.serial && this.motion && a.serial !== undefined) {      // the bike rolls in from where it was
        const from = sts.find(o => was[o.id] === st.serial); a.bike.position.x = from ? this.assets[from.id].homeX : a.homeX - 5.7;
      }
      a.serial = st.serial || null;
      this.paint(a.strip, t || "line", t ? 0.7 : 0); this.paint(a.lamp, t || "line", t ? 0.9 : 0);
      a.bike.visible = !!st.serial;
      this.paint(a.body, st.status === "missed" ? "stop" : "pop");
      this.set(a.tag, `<b>${st.name}</b><span data-t="${t}">${st.serial ? `Bike ${st.serial} · ` : ""}${st.status}</span>${st.bike?.held ? `<span data-t="stop">held: ${st.bike.held.reason}</span>` : ""}`);
      a.tag.boost = st.status === "missed";
    });
    if (this.has("mould")) for (const id of ["M4", "M6"]) {
      const a = this.assets[id], m = P.machines[id], permit = Object.values(P.lockout_permits).find(p => p.machine_id === id && p.status === "open");
      const t = { running: "ok", down: "stop", setup: "wait", "locked out": "warn" }[m.status] || "";
      this.paint(a.lamp, t || "line", t ? 0.9 : 0);
      m.lockout_list.forEach((pt, i) => { const on = permit && pt.id in permit.locks; this.paint(a.locks[i], on ? "ok" : permit ? "stop" : "line", on || permit ? 0.35 : 0); a.locks[i].visible = true; });
      for (let i = m.lockout_list.length; i < 3; i++) a.locks[i].visible = false;
      a.fence.visible = !!permit; a.running = m.status === "running" && !permit;
      const order = Object.entries(P.orders).find(([, o]) => o.machine_id === id && o.qty_left > 0);
      const locked = permit ? `${Object.keys(permit.locks).length} of ${m.lockout_list.length} locked` : "";
      this.set(a.tag, `<b>${m.name}</b><span data-t="${t}">${m.status}${locked ? " · " + locked : ""}</span>${order ? `<span data-t="wait">Order ${order[0]} · due ${order[1].due}</span>` : ""}`);
    }
    const round = P.inspection_rounds["R-1"], openWO = Object.values(P.work_orders).filter(w => w.status === "open").map(w => w.machine_id);
    if (this.has("pumps")) for (const id of round.machines) {
      const a = this.assets[id], last = Object.values(P.readings).filter(r => r.machine_id === id).pop();
      const t = openWO.includes(id) ? "stop" : round.done.includes(id) ? "ok" : "";
      this.paint(a.disc, t || "panel"); a.spin = P.machines[id]?.status !== "down"; a.alarm = openWO.includes(id);
      this.set(a.tag, last ? `<b>${id}</b><span data-t="${t}">${last.value} mm/s</span>` : `<b>${id}</b>`);
    }
    if (this.has("tank")) { const ep = Object.values(P.entry_permits).find(p => p.status === "open"), req = [...state.entries].reverse().find(e => e.kind === "request_confined_entry");
      const t = ep ? "warn" : req?.status === "blocked" ? "stop" : "";
      this.paint(this.assets["TANK-2"].ring, t || "panel"); this.assets["TANK-2"].still = !!ep;
      this.set(this.assets["TANK-2"].tag, `<b>Effluent Tank 2</b><span data-t="${t}">${ep ? `${personName(state, ep.entrant)} inside` : req?.status === "blocked" ? "entry refused" : "nobody inside"}</span>`); }
    if (this.has("dock")) { const grn = Object.values(P.goods_receipts), waiting = state.entries.find(e => e.kind === "record_goods_receipt" && e.status === "pending_approval");
      const t = waiting ? "warn" : grn.length ? "ok" : "", a = this.assets["DOCK-1"];
      this.paint(a.ring, t || "panel"); a.hold = !!waiting;
      a.crates.forEach((c, k) => (c.visible = k >= grn.length * 3));
      this.set(a.tag, `<b>Supplier truck</b><span data-t="${t}">${waiting ? "held: waiting for stores" : `${grn.length} of ${Object.keys(state.reference.invoices).length} deliveries received`}</span>`);
      const held = Object.values(P.reservations).filter(r => (r.status || "held") === "held").length, picks = Object.values(P.picks).filter(p => p.status === "open").length;
      this.set(this.assets.STORES.tag, `<b>Stores</b><span>${[held ? `${held} held for a repair` : "", picks ? `${picks} pick on its way` : ""].filter(Boolean).join(" · ") || "in stock"}</span>`); }
    if (this.has("line2")) for (const [sid, st] of Object.entries(P.line_stock)) {
      const a = this.assets[sid], [item, v] = Object.entries(st.items)[0], low = v.qty < v.min, f = Math.max(0.08, Math.min(1, v.qty / (v.min * 3)));
      a.bin.scale.y = f; a.bin.position.y = top + 0.9 + 0.5 * f; this.paint(a.bin, low ? "stop" : "ok");
      this.set(a.tag, `<b>${st.name}</b><span data-t="${low ? "stop" : "ok"}">${cap(item)} ${v.qty}${low ? ` · below ${v.min}` : ""}</span>`);
    }
    if (this.has("office")) {   // the desks: orders booked and waiting at the sales desk, the last question at the MD's desk
      const so = state.entries.filter(e => e.kind === "book_sales_order"), waiting = so.filter(e => e.status === "pending_approval").length;
      const booked = Object.keys(P.sales_orders || {}).length, refused = so.length && so[so.length - 1].status === "blocked";
      const t = waiting ? "warn" : refused ? "stop" : booked ? "ok" : "", a = this.assets["SALES-DESK"];
      this.paint(a.strip, t || "line", t ? 0.7 : 0);
      this.set(a.tag, `<b>Sales desk</b><span data-t="${t}">${waiting ? "discount waiting for the sales manager" : refused ? "last order refused" : `${booked} order${booked === 1 ? "" : "s"} booked`}</span>`);
      a.tag.boost = !!waiting || !!refused;
      const asked = [...state.events].reverse().find(e => e.type === "lookup" && !e.entry_id && e.question === "order_delay"), m = this.assets["MD-DESK"];
      this.paint(m.strip, asked ? "wait" : "line", asked ? 0.7 : 0);
      this.set(m.tag, `<b>MD's desk</b><span data-t="${asked ? "wait" : ""}">${asked ? `answered from ${asked.items.filter(i => i.url).length} ERPNext records` : "no question yet"}</span>`);
    }
    // people
    const pos = this._who(peoplePositions(state));
    for (const p of this.people.values()) p.shown = false;
    for (const [id, q] of Object.entries(pos)) {
      let p = this.people.get(id);
      if (!p) { p = { ...this._person(), pos: new THREE.Vector3(X(q.x), top, Z(q.y)), tag: this.label(`<b>${q.name}</b>`, "person", new THREE.Vector3()) }; this.people.set(id, p); }
      const mine = [...state.entries].reverse().find(e => e.speaker === id), w = q.phone || q.inside ? null : this._workSpot(state, id, mine);
      p.home = w ? new THREE.Vector3(w.x, top, w.z) : new THREE.Vector3(X(q.x), top, Z(q.y));
      p.look = w ? [w.lx, w.lz] : [p.home.x, p.home.z - 2];
      p.pose = q.stopped ? "stop" : q.phone ? "idle" : "work"; p.pace = !w || !mine;      // nobody paces while Audrey has stopped them
      p.target = p.home.clone(); p.shown = true;
      p.body.color.copy(q.stopped ? this.c.stop : q.asked ? this.c.warn : q.phone ? this.c.muted : this.c.wait);
      // the forklift driver is on the forklift (drawn there) until his own work puts him somewhere else
      const driving = this.assets["DOCK-1"] && q.role === "forklift_driver" && q.at === "STORES" && !mine;
      p.halo.visible = !!q.asked; p.inside = !!q.inside; p.g.visible = !q.inside && !driving; p.asked = !!q.asked;
      this.set(p.tag, `<b>${q.name}</b>${q.asked ? '<span data-t="warn">approval waiting</span>' : q.inside ? '<span data-t="warn">inside the tank</span>' : ""}`);
      p.tag.boost = q.asked || q.stopped;
      if (!this.motion) p.pos.copy(p.target);
    }
    for (const p of this.people.values()) if (!p.shown) p.g.visible = false;
    this.pos = pos;
    // latest decision ring
    const last = state.latest !== undefined ? state.entries.find(e => e.id === state.latest) : latestEntry(state);
    const box = last && this.assets[last.location] && BOX[last.location];
    this.ringMark.visible = !!box;
    for (const a of Object.values(this.assets)) a.tag.focus = false;
    if (box) this.assets[last.location].tag.focus = true;   // the place of the latest decision keeps its label
    if (box) {
      const [x, y, w, h] = box; this.ringMark.position.set(X(x + w / 2), top + 0.06, Z(y + h / 2));
      this.ringR = Math.max(L(w), L(h)) * 0.62; this.ringMark.scale.setScalar(this.ringR);
      this.ringMark.material.color.copy(this.c[decision(last.status).tone] || this.c.wait);
    }
    // routes: approval waiting (work -> supervisor), picks (stores -> station)
    for (const c of [...this.routes.children]) { c.geometry.dispose(); this.routes.remove(c); }
    for (const e of state.entries.filter(x => x.status === "pending_approval")) {
      const from = (this.assets[e.location] && SPOT(e.location)) || (pos[e.speaker] && [pos[e.speaker].x, pos[e.speaker].y]);
      const to = Object.values(pos).find(q => q.role === e.approver_role);
      if (from && to) this._arc([X(from[0]), Z(from[1])], [X(to.x), Z(to.y)], this.c.warn);
    }
    if (this.assets.STORES) for (const pk of Object.values(P.picks).filter(p => p.status === "open" && this.assets[p.station_id])) {
      const [ax, ay] = SPOT("STORES"), [bx, by, bw, bh] = BOX[pk.station_id];
      this._arc([X(ax), Z(ay - 30)], [X(bx + bw / 2), Z(by + bh / 2)], this.c.wait);
    }
    // the latest thing said, over the person
    const u = [...state.events].reverse().find(e => e.type === "utterance");
    if (this.showBubble && u && this.people.get(u.speaker)?.shown) {
      const stop = u.interrupt || (u.who === "audrey" && /^(Ruko|Stop|Do not|Restart nahi|Bahut kam)/i.test(u.text));
      this.bubble.e.className = `f3-tag f3-bubble ${u.who}${stop ? " stop" : ""}`;
      const text = u.text.length > 90 ? u.text.slice(0, 88).replace(/\s+\S*$/, "") + "…" : u.text;   // the full line is in the voice lane
      this.set(this.bubble, `<small>${u.who === "audrey" ? `${u.first ? "Audrey calls" : "Audrey →"} ${personName(state, u.speaker)}` : `${personName(state, u.speaker)} said`}</small><span>${u.who === "worker" ? "“" : ""}${text.replace(/</g, "&lt;")}${u.who === "worker" ? "”" : ""}</span>`);
      this.bubble.who = u.speaker; this.bubble.active = true;
    } else this.bubble.active = false;
  }

  // who stands in this scene: anyone working inside one of its areas, and the scenario's own people on the phone
  _who(all) {
    const out = {}, phone = this.zones.find(z => z.id === "phone"), inside = (q, r) => q.x >= r[0] && q.x <= r[0] + r[2] && q.y >= r[1] - 20 && q.y <= r[1] + r[3] + 10;
    let n = 0;
    for (const [id, q] of Object.entries(all)) {
      if (q.phone) { if (phone && this.cast.has(id)) out[id] = { ...q, x: phone.r[0] + 30 + n++ * 142, y: phone.r[1] + 47 }; continue; }
      if (this.zones.some(z => z.id !== "phone" && inside(q, z.r))) out[id] = q;
    }
    return out;
  }

  // a dashed arc with a travelling dot at its head
  _arc(a, b, color) {
    const s = new THREE.Vector3(a[0], 0.45, a[1]), e = new THREE.Vector3(b[0], 0.45, b[1]);
    const mid = s.clone().lerp(e, 0.5); mid.y = 2.4 + s.distanceTo(e) * 0.12;
    const line = new THREE.Line(new THREE.BufferGeometry().setFromPoints(new THREE.QuadraticBezierCurve3(s, mid, e).getPoints(40)),
      new THREE.LineDashedMaterial({ color, dashSize: 0.3, gapSize: 0.2 }));
    line.computeLineDistances(); this.routes.add(line);
  }

  // ---------------------------------------------------------------- camera
  // everything this scene holds: the middle of its areas and the corners a view has to keep in frame
  _bounds() {
    const rs = this.zones.map(z => z.r);
    const x0 = Math.min(...rs.map(r => r[0])), y0 = Math.min(...rs.map(r => r[1])), x1 = Math.max(...rs.map(r => r[0] + r[2])), y1 = Math.max(...rs.map(r => r[1] + r[3])) + FRONT;
    return { c: new THREE.Vector3(X((x0 + x1) / 2), 1.1, Z((y0 + y1) / 2)), half: Math.hypot(L(x1 - x0), L(y1 - y0)) / 2,
      corners: [[x0, y0], [x1, y0], [x0, y1], [x1, y1]].flatMap(([x, y]) => [0, y === y0 ? HALL : 2].map(h => new THREE.Vector3(X(x), h, Z(y)))) };
  }
  // what Close and Follow look at: the place of the latest decision, or the person being spoken with
  _focus(v) {
    const who = [this.orbWho, this.bubble.active && this.bubble.who, [...this.people].find(([, p]) => p.shown && p.asked)?.[0], [...this.people].find(([, p]) => p.shown && p.g.visible)?.[0]]
      .map(id => id && this.people.get(id)).find(p => p && p.shown);
    if (v === "close" && this.ringMark.visible) return new THREE.Vector3(this.ringMark.position.x, 1.1, this.ringMark.position.z);
    return who ? new THREE.Vector3(who.pos.x, 1.1, who.pos.z) : this._bounds().c;
  }
  // where the camera sits along `dir` so every corner is in frame, with the area centred in the picture
  _fit(c0, corners, dir) {
    const cam = this.cam, keepP = cam.position.clone(), keepQ = cam.quaternion.clone(), d = new THREE.Vector3(...dir).normalize(), q = new THREE.Vector3(), c = c0.clone();
    const place = m => { cam.position.copy(c).addScaledVector(d, m); cam.lookAt(c); cam.updateMatrixWorld(); };
    let hi = 260;
    for (let pass = 0; pass < 4; pass++) {
      let lo = 3; hi = 260;
      for (let i = 0; i < 20; i++) {
        const m = (lo + hi) / 2; place(m);
        if (corners.every(p => { q.copy(p).project(cam); return q.z < 1 && Math.abs(q.x) < 0.93 && q.y < 0.86 && q.y > -0.8; })) hi = m; else lo = m;
      }
      // slide the look-at point so the corners sit evenly around the middle of the frame
      place(hi); const bx = [1, -1], by = [1, -1];
      for (const p of corners) { q.copy(p).project(cam); bx[0] = Math.min(bx[0], q.x); bx[1] = Math.max(bx[1], q.x); by[0] = Math.min(by[0], q.y); by[1] = Math.max(by[1], q.y); }
      const hh = Math.tan((cam.fov * Math.PI) / 360) * hi, right = new THREE.Vector3().setFromMatrixColumn(cam.matrixWorld, 0), up = new THREE.Vector3().setFromMatrixColumn(cam.matrixWorld, 1);
      c.addScaledVector(right, ((bx[0] + bx[1]) / 2) * hh * cam.aspect).addScaledVector(up, ((by[0] + by[1]) / 2 - 0.03) * hh);
    }
    cam.position.copy(keepP); cam.quaternion.copy(keepQ); cam.updateMatrixWorld();
    return { pos: c.clone().addScaledVector(d, hi), target: c };
  }
  setView(v, instant) {
    this._mark(v);
    if (!this.host.clientWidth || !this.host.clientHeight) return;
    const b = this._bounds(); let c = b.c, corners = b.corners;
    if (v === "close" || v === "follow") { c = this._focus(v); corners = [-4.6, 4.6].flatMap(dx => [-3, 3].flatMap(dz => [0, 3.4].map(h => new THREE.Vector3(c.x + dx, h, c.z + dz)))); }
    this.fly = this._fit(c, corners, VIEWS[v]);
    if (instant || !this.motion) { this.cam.position.copy(this.fly.pos); this.controls.target.copy(this.fly.target); this.fly = null; this.controls.update(); }
  }
  resetView() {
    const b = this._bounds(), s = b.half + 4;
    this.gridFloor.material.uniforms.uC.value.set(b.c.x, b.c.z); this.gridFloor.position.set(b.c.x, -0.02, b.c.z); this.ground.position.set(b.c.x, -0.01, b.c.z);
    this.key.position.set(b.c.x + 11, 24, b.c.z + 15); this.key.target.position.set(b.c.x, 0, b.c.z);
    Object.assign(this.key.shadow.camera, { left: -s, right: s, top: s, bottom: -s, near: 1, far: 80 }); this.key.shadow.camera.updateProjectionMatrix();
    this.resize(true);
  }
  resize(reset) {
    const w = this.host.clientWidth, h = this.host.clientHeight; if (!w || !h) return;
    this.cam.aspect = w / h; this.cam.updateProjectionMatrix(); this.renderer.setSize(w, h);
    if (reset || !this.placed) { this.placed = true; this.setView("iso", true); }
    else if (this.view && this.view !== "follow") this.setView(this.view, true);       // a preset keeps the area in frame at any size
  }

  frame(now) {
    const dt = Math.min(0.05, (now - this.last) / 1000); this.last = now; this.t += dt;
    for (const p of this.people.values()) {
      if (!p.target) continue;
      // at their own station a worker moves between two spots of the job every few seconds
      if (p.pose === "work" && p.pace && this.motion) p.target.set(p.home.x + (Math.sin(this.t * 0.45 + p.phase) > 0 ? 0.45 : -0.45), p.home.y, p.home.z);
      else p.target.copy(p.home);
      const d = p.target.clone().sub(p.pos), dist = d.length(), moving = dist > 0.04 && this.motion;
      if (dist > 0.01) p.pos.add(d.clone().multiplyScalar(Math.min(1, (dt * 2.6) / Math.max(dist, 0.001))));
      p.g.position.copy(p.pos);
      // face the way they walk; standing, face the work (or the viewer, when stopped or on the phone)
      const want = moving ? Math.atan2(d.x, d.z) : p.pose === "work" ? Math.atan2(p.look[0] - p.pos.x, p.look[1] - p.pos.z) : 0;
      let turn = want - p.g.rotation.y; turn = Math.atan2(Math.sin(turn), Math.cos(turn)); p.g.rotation.y += turn * (this.motion ? Math.min(1, dt * 9) : 1);
      const k = this.motion ? Math.min(1, dt * 12) : 1, sw = moving ? Math.sin(this.t * 9 + p.phase) * 0.65 : 0, ease = (o, v) => (o.rotation.x += (v - o.rotation.x) * k);
      ease(p.legs[0], sw); ease(p.legs[1], -sw);
      if (moving) { ease(p.arms[0], -sw * 0.7); ease(p.arms[1], sw * 0.7); }
      else if (p.pose === "work") { const m = this.motion ? this.t * 4.2 + p.phase : 0; ease(p.arms[0], -1.15 + Math.sin(m) * 0.32); ease(p.arms[1], -0.85 + Math.sin(m + 1.9) * 0.32); }
      else if (p.pose === "stop") { ease(p.arms[0], 0); ease(p.arms[1], -2.5); }            // one hand up: stopped
      else { ease(p.arms[0], 0); ease(p.arms[1], 0); }
      if (p.halo.visible && this.motion) p.halo.scale.setScalar(1 + Math.sin(this.t * 4) * 0.15);
    }
    for (const a of Object.values(this.assets)) {
      if (a.bike && a.bike.position.x !== a.homeX) { const dx = a.homeX - a.bike.position.x; a.bike.position.x = Math.abs(dx) < 0.02 || !this.motion ? a.homeX : a.bike.position.x + Math.sign(dx) * Math.min(Math.abs(dx), dt * 2.4); }
      if (a.moving) { const open = a.running && this.motion ? (Math.sin(this.t * 1.5) * 0.5 + 0.5) * 0.42 : 0; for (const [m, x0] of a.moving) m.position.x += (x0 - open - m.position.x) * Math.min(1, dt * 6); }
    }
    if (this.motion) for (const fn of this.ambient) fn(this.t, dt);
    { const h = this.orbWho && this.head(this.orbWho, 1.25);
      this.orb.visible = !!h;
      if (h) { const want = h.add(new THREE.Vector3(0.6, 0.35 + (this.motion ? Math.sin(this.t * 2.2) * 0.06 : 0), 0.15)); this.orb.position.lerp(want, this.orb.userData.placed ? Math.min(1, dt * 6) : 1); this.orb.userData.placed = true;
        this.orbCore.material.emissiveIntensity = this.orbTalking ? 1.4 + (this.motion ? Math.sin(this.t * 9) * 0.4 : 0) : 0.45;
        if (this.motion) this.orbRing.rotation.z += dt * (this.orbTalking ? 2 : 0.4); } }
    if (this.ringMark.visible && this.motion) { this.ringMark.material.opacity = 0.6 + Math.sin(this.t * 3) * 0.35; this.ringMark.scale.setScalar(this.ringR * (1 + Math.sin(this.t * 3) * 0.04)); }
    if (this.fly) {                                    // ease into a preset
      const k = 1 - Math.exp(-dt * 7); this.cam.position.lerp(this.fly.pos, k); this.controls.target.lerp(this.fly.target, k);
      if (this.cam.position.distanceTo(this.fly.pos) < 0.02) this.fly = null;
    } else if (this.view === "follow") {               // carry the camera with the person
      const d = this._focus("follow").sub(this.controls.target).multiplyScalar(this.motion ? Math.min(1, dt * 3) : 1);
      this.cam.position.add(d); this.controls.target.add(d);
    }
    this.controls.update();
    this.renderer.render(this.scene, this.cam);
    this._project();
  }

  _project() {
    const w = this.host.clientWidth, h = this.host.clientHeight, v = new THREE.Vector3(), cand = [];
    for (const it of this.labels) {
      let pt = it.point;
      if ((it.kind === "zone" && !this.show.zones) || (it.kind.startsWith("asset") && !this.show.labels)) { it.e.hidden = true; continue; }
      if (it.kind === "person" || it === this.bubble) {
        const id = it === this.bubble ? this.bubble.who : [...this.people.entries()].find(([, p]) => p.tag === it)?.[0];
        const p = this.people.get(id); if (!p || !p.shown || !p.g.visible && it !== this.bubble) { it.e.hidden = true; continue; }
        pt = new THREE.Vector3(p.pos.x, p.pos.y + (it === this.bubble ? 2.2 : 1.78), p.pos.z);
      }
      if (it === this.bubble && (!this.bubble.active || w < 520)) { it.e.hidden = true; continue; }   // narrow: the voice lane above already shows the line
      v.copy(pt).project(this.cam);
      const vis = v.z < 1 && Math.abs(v.x) < 1.05 && Math.abs(v.y) < 1.05;
      if (!vis) { it.e.hidden = true; continue; }
      it.e.hidden = false;
      if (it.dirty) { it.w = it.e.offsetWidth; it.h = it.e.offsetHeight; it.dirty = false; }
      it.sx = (v.x * 0.5 + 0.5) * w; it.sy = (-v.y * 0.5 + 0.5) * h; cand.push(it);
    }
    const rank = it => it.prio + (it.boost ? 3 : 0) + (it.focus ? 4 : 0);
    cand.sort((a, b) => rank(b) - rank(a));
    const placed = [];
    for (const it of cand) {
      const left = it.anchor === "start" ? it.sx : it.sx - it.w / 2, up = it.kind === "bubble" || it.kind === "person";
      const r = { x: Math.max(4, Math.min(w - it.w - 4, left)), y: Math.max(4, up ? it.sy - it.h : it.sy - it.h / 2), w: it.w, h: it.h };   // stay inside the frame
      if (placed.some(q => r.x < q.x + q.w + 3 && r.x + r.w + 3 > q.x && r.y < q.y + q.h + 3 && r.y + r.h + 3 > q.y)) { it.e.hidden = true; continue; }
      placed.push(r);
      it.e.style.transform = `translate(${Math.round(r.x)}px, ${Math.round(r.y)}px)`;
    }
  }
}
