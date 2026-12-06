"""The simulated camera: what a worker can show Audrey through their phone, per plant area.

Each shot is a still the Talk panel streams to Gemini Live as camera frames, as a real phone
camera would. The pictures are drawn by ``scripts/make_camera_shots.py`` from the values here, so
what is on them matches the plant seed exactly (invoice 7719, serial SM-8841, ...). A worker can
also use their real webcam; then nothing here is involved.

The rule does not change with a camera: Audrey reads serials, numbers and readings from the
picture, says what she read, and the read-back and the plant rules still decide what is saved.
"""

from __future__ import annotations

from pathlib import Path

WEB_DIR = Path(__file__).parent / "web" / "camera"

# id, area page, what the worker would call it, what is on it (for the page and the Timeline)
SHOTS: list[dict] = [
    {"id": "dock-invoice-7719", "area": "dock", "title": "Invoice 7719",
     "shows": "SKF Distributors invoice 7719 for PO 4500123: 50 boxes of bearing 6205"},
    {"id": "dock-damaged-boxes", "area": "dock", "title": "Two crushed boxes",
     "shows": "Two boxes of bearing 6205 with crushed corners, labelled 6205-2RS, from the SKF delivery"},
    {"id": "dock-invoice-7733", "area": "dock", "title": "Invoice 7733",
     "shows": "Sealmax invoice 7733 for PO 4500131: 10 pieces of main seal"},
    {"id": "moulding-servo-plate", "area": "moulding", "title": "Servo motor nameplate",
     "shows": "Nameplate of the servo motor on Moulding Machine 4: Servotek, serial SM-8841"},
    {"id": "moulding-lockout-board", "area": "moulding", "title": "Lockout points on Machine 4",
     "shows": "Moulding Machine 4: electrical isolator locked, hydraulic valve 2 locked, pneumatic air line open"},
    {"id": "line-1-torque-low", "area": "line-1", "title": "Torque wrench: 4.2 N·m",
     "shows": "Digital torque wrench on the rear brake anchor bolt of bike 1041 showing 4.2 N·m"},
    {"id": "line-1-torque-ok", "area": "line-1", "title": "Torque wrench: 7.0 N·m",
     "shows": "Digital torque wrench on the rear brake anchor bolt of bike 1041 showing 7.0 N·m"},
    {"id": "line-2-bin-m8", "area": "line-2", "title": "M8 bolt bin at Station 3",
     "shows": "The M8 bolt bin at Station 3, nearly empty; its label says refill at 200"},
    {"id": "pump-house-vibration", "area": "pump-house", "title": "Vibration meter on Pump 7",
     "shows": "Vibration meter on Pump 7 reading 6.2 mm/s, bearing temperature 71 °C"},
    {"id": "tank-gas-detector", "area": "tank", "title": "Gas detector at Tank 2",
     "shows": "Four-gas detector at Effluent Tank 2: O2 20.8 %, H2S 0 ppm, CO 0 ppm, LEL 0 %"},
    {"id": "tank-gas-low-o2", "area": "tank", "title": "Gas detector: low oxygen",
     "shows": "Four-gas detector at Effluent Tank 2 in alarm: O2 18.9 %, H2S 2 ppm"},
    {"id": "office-order-note", "area": "office", "title": "Order note from the call",
     "shows": "A handwritten note: Sharma Motors, 200 housing covers, Friday, 8 % off"},
]


def shots(area: str | None = None) -> list[dict]:
    """The shots for one area (all when area is None), with the image's URL; only those whose picture exists."""
    out = []
    for s in SHOTS:
        if area and s["area"] != area:
            continue
        if (WEB_DIR / f"{s['id']}.jpg").exists():
            out.append({**s, "url": f"/static/camera/{s['id']}.jpg"})
    return out


def by_id(shot_id: str) -> dict | None:
    return next((s for s in SHOTS if s["id"] == shot_id), None)
