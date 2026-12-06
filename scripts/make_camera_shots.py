"""Draw the simulated camera shots (src/audrey/camera.py) as phone-photo-like JPEGs.

    .venv/bin/python scripts/make_camera_shots.py          # writes src/audrey/web/camera/<id>.jpg

Drawn, not generated: every number on them is exactly the plant seed's (invoice 7719, serial SM-8841,
torque 4.2 / 7.0 N·m, ...), so what Audrey reads can be checked. Needs Pillow (a dev dependency) and the
DejaVu fonts (fonts-dejavu on Debian/Ubuntu).
"""

from __future__ import annotations

import random
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from audrey.camera import SHOTS, WEB_DIR  # noqa: E402

W, H = 800, 600
FONTS = Path("/usr/share/fonts/truetype/dejavu")


def font(name: str, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(FONTS / name), size)


SANS, BOLD, MONO, MONOB, SERIF_I = "DejaVuSans.ttf", "DejaVuSans-Bold.ttf", "DejaVuSansMono.ttf", "DejaVuSansMono-Bold.ttf", "DejaVuSerif-Italic.ttf"


def backdrop(top: tuple, bottom: tuple) -> Image.Image:
    """A soft vertical gradient with grain: the floor, a bench, a wall behind what is shown."""
    im = Image.new("RGB", (W, H))
    d = ImageDraw.Draw(im)
    for y in range(H):
        t = y / H
        d.line([(0, y), (W, y)], fill=tuple(int(a + (b - a) * t) for a, b in zip(top, bottom)))
    rnd = random.Random(7)
    px = im.load()
    for _ in range(W * H // 6):
        x, y = rnd.randrange(W), rnd.randrange(H)
        r, g, b = px[x, y]
        n = rnd.randint(-10, 10)
        px[x, y] = (max(0, min(255, r + n)), max(0, min(255, g + n)), max(0, min(255, b + n)))
    return im


def place(base: Image.Image, layer: Image.Image, center: tuple[int, int], angle: float) -> None:
    """Put a drawn object on the backdrop, tilted as a hand-held phone sees it, with a soft shadow."""
    rot = layer.rotate(angle, expand=True, resample=Image.BICUBIC)
    shadow = Image.new("RGBA", rot.size, (0, 0, 0, 0))
    shadow.putalpha(rot.getchannel("A").point(lambda a: int(a * .45)))
    shadow = shadow.filter(ImageFilter.GaussianBlur(10))
    x, y = center[0] - rot.width // 2, center[1] - rot.height // 2
    base.paste(shadow, (x + 8, y + 12), shadow)
    base.paste(rot, (x, y), rot)


def finish(im: Image.Image) -> Image.Image:
    """Phone-camera softness and a vignette."""
    im = im.filter(ImageFilter.GaussianBlur(.6))
    vig = Image.new("L", (W, H), 0)
    ImageDraw.Draw(vig).ellipse((-W * .25, -H * .3, W * 1.25, H * 1.3), fill=255)
    vig = vig.filter(ImageFilter.GaussianBlur(120))
    dark = Image.new("RGB", (W, H), (0, 0, 0))
    return Image.composite(im, dark, vig.point(lambda v: 90 + int(v * 165 / 255)))


def card(w: int, h: int, fill, radius: int = 8, outline=None) -> tuple[Image.Image, ImageDraw.ImageDraw]:
    layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    d.rounded_rectangle((0, 0, w - 1, h - 1), radius, fill=fill, outline=outline, width=3 if outline else 0)
    return layer, d


# ----------------------------------------------------------------- the shots
def invoice(no: str, supplier: str, po: str, item: str, qty: str, unit: str) -> Image.Image:
    im = backdrop((120, 96, 70), (84, 64, 44))          # cardboard on the dock
    p, d = card(470, 520, (250, 249, 244), 4)
    d.text((30, 26), supplier, font=font(BOLD, 28), fill=(20, 45, 95))
    d.text((30, 64), "Industrial bearings & seals · GSTIN 29ABCDE1234F1Z5", font=font(SANS, 13), fill=(90, 90, 90))
    d.line((30, 92, 440, 92), fill=(20, 45, 95), width=3)
    d.text((30, 106), "TAX INVOICE", font=font(BOLD, 22), fill=(30, 30, 30))
    rows = [("Invoice No.", no), ("Date", "05-12-2026"), ("Buyer", "Audrey Motors"), ("PO No.", po)]
    for i, (k, v) in enumerate(rows):
        d.text((30, 146 + i * 30), k, font=font(SANS, 17), fill=(80, 80, 80))
        d.text((190, 146 + i * 30), v, font=font(MONOB, 19), fill=(15, 15, 15))
    y = 290
    d.rectangle((30, y, 440, y + 34), fill=(225, 230, 240))
    for x, t in ((40, "Item"), (290, "Qty"), (360, "Unit")):
        d.text((x, y + 7), t, font=font(BOLD, 16), fill=(30, 30, 30))
    d.text((40, y + 48), item, font=font(SANS, 18), fill=(15, 15, 15))
    d.text((290, y + 46), qty, font=font(MONOB, 22), fill=(15, 15, 15))
    d.text((360, y + 48), unit, font=font(SANS, 18), fill=(15, 15, 15))
    d.line((30, y + 86, 440, y + 86), fill=(200, 200, 200), width=1)
    d.text((30, 470), "Goods received in good order: ____________", font=font(SANS, 14), fill=(110, 110, 110))
    place(im, p, (W // 2, H // 2 + 10), 3.5)
    return finish(im)


def damaged_boxes() -> Image.Image:
    im = backdrop((150, 150, 150), (95, 95, 98))        # dock floor
    d = ImageDraw.Draw(im)
    boxes = [(110, 250), (290, 250), (470, 250), (200, 90), (380, 90)]
    for i, (x, y) in enumerate(boxes):
        crushed = i in (1, 4)
        top = [(x, y), (x + 160, y), (x + 190, y - 30), (x + 30, y - 30)]
        front = [(x, y), (x + 160, y), (x + 160, y + 150), (x, y + 150)]
        side = [(x + 160, y), (x + 190, y - 30), (x + 190, y + 120), (x + 160, y + 150)]
        if crushed:   # a caved-in corner and a split along the top edge
            front = [(x, y + 34), (x + 70, y + 10), (x + 160, y + 46), (x + 160, y + 150), (x, y + 150)]
            top = [(x, y + 34), (x + 70, y + 10), (x + 160, y + 46), (x + 190, y - 8), (x + 30, y - 30)]
        d.polygon(top, fill=(196, 160, 110), outline=(110, 80, 50))
        d.polygon(front, fill=(176, 138, 92), outline=(110, 80, 50))
        d.polygon(side, fill=(150, 116, 76), outline=(110, 80, 50))
        if crushed:
            d.line([(x + 20, y + 40), (x + 70, y + 60), (x + 110, y + 48), (x + 150, y + 76)], fill=(80, 55, 30), width=4)
            d.line([(x + 40, y + 90), (x + 90, y + 120)], fill=(80, 55, 30), width=3)
        d.rectangle((x + 22, y + 92, x + 138, y + 140), fill=(245, 245, 240), outline=(60, 60, 60))
        d.text((x + 30, y + 96), "SKF", font=font(BOLD, 15), fill=(20, 45, 95))
        d.text((x + 30, y + 116), "6205-2RS x10", font=font(MONO, 13), fill=(20, 20, 20))
    return finish(im)


def nameplate() -> Image.Image:
    im = backdrop((78, 86, 92), (52, 58, 64))          # the motor housing
    p, d = card(480, 290, (206, 211, 206), 14, outline=(45, 45, 45))
    for cx, cy in ((22, 22), (458, 22), (22, 268), (458, 268)):
        d.ellipse((cx - 8, cy - 8, cx + 8, cy + 8), fill=(150, 150, 150), outline=(80, 80, 80))
    d.text((34, 24), "SERVOTEK", font=font(BOLD, 36), fill=(20, 40, 90))
    lines = ["AC SERVO MOTOR  STK-750", "SERIAL   SM-8841", "750 W    3000 rpm   IP65", "MFD 06/2026   MADE IN INDIA"]
    for i, line in enumerate(lines):
        d.text((34, 86 + i * 44), line, font=font(MONOB if i == 1 else MONO, 26 if i == 1 else 22), fill=(15, 15, 15))
    place(im, p, (W // 2, H // 2), -2.5)
    return finish(im)


def lockout_board() -> Image.Image:
    im = backdrop((70, 76, 80), (44, 48, 52))
    d = ImageDraw.Draw(im)
    d.text((40, 30), "MOULDING MACHINE 4 · ENERGY ISOLATION POINTS", font=font(BOLD, 22), fill=(240, 200, 40))
    points = [("ELECTRICAL ISOLATOR", True), ("HYDRAULIC VALVE 2", True), ("PNEUMATIC AIR LINE", False)]
    for i, (name, locked) in enumerate(points):
        x = 40 + i * 250
        d.rounded_rectangle((x, 100, x + 220, 520), 10, fill=(58, 64, 70), outline=(110, 110, 110), width=2)
        d.text((x + 14, 116), name, font=font(BOLD, 16), fill=(235, 235, 235))
        d.rounded_rectangle((x + 60, 170, x + 160, 270), 8, fill=(90, 96, 100))   # the isolator / valve body
        d.ellipse((x + 92, 202, x + 128, 238), fill=(30, 30, 30))
        if locked:
            d.arc((x + 80, 270, x + 140, 330), 180, 360, fill=(200, 200, 200), width=8)
            d.rounded_rectangle((x + 70, 300, x + 150, 380), 8, fill=(200, 40, 40))
            d.rectangle((x + 50, 400, x + 170, 470), fill=(255, 230, 80), outline=(0, 0, 0))
            d.text((x + 58, 408), "DANGER", font=font(BOLD, 18), fill=(200, 0, 0))
            d.text((x + 58, 436), "LOCKED: KUMAR", font=font(SANS, 13), fill=(0, 0, 0))
        else:
            d.text((x + 50, 330), "NO LOCK", font=font(BOLD, 24), fill=(120, 220, 120))
            d.text((x + 36, 370), "valve handle OPEN", font=font(SANS, 16), fill=(220, 220, 220))
    return finish(im)


def lcd_device(body, title: str, rows: list[tuple[str, str]], alarm: bool = False, big: str | None = None) -> Image.Image:
    im = backdrop((95, 100, 104), (60, 64, 68))
    p, d = card(420, 500, body, 30, outline=(30, 30, 30))
    d.text((34, 22), title, font=font(BOLD, 22), fill=(25, 25, 25))
    lcd = (40, 70, 380, 380)
    d.rounded_rectangle(lcd, 10, fill=(170, 200, 150) if not alarm else (225, 160, 150), outline=(40, 40, 40), width=3)
    if big:
        d.text((60, 120), big, font=font(MONOB, 70), fill=(20, 30, 20))
        y0 = 240
    else:
        y0 = 92
    for i, (k, v) in enumerate(rows):
        d.text((60, y0 + i * 66), k, font=font(MONO, 26), fill=(30, 40, 30))
        d.text((200, y0 + i * 66 - 4), v, font=font(MONOB, 34), fill=(15, 25, 15))
    if alarm:
        d.text((60, 392), "ALARM", font=font(BOLD, 28), fill=(200, 0, 0))
    for i in range(3):
        d.ellipse((90 + i * 90, 420, 140 + i * 90, 470), fill=(60, 60, 60), outline=(20, 20, 20))
    place(im, p, (W // 2, H // 2), -4)
    return finish(im)


def bin_label() -> Image.Image:
    im = backdrop((180, 180, 176), (130, 130, 126))
    p, d = card(520, 380, (40, 90, 170), 16)
    d.rectangle((20, 120, 500, 360), fill=(30, 70, 140))
    rnd = random.Random(3)
    for _ in range(26):   # a few bolts left at the bottom
        x, y = rnd.randint(40, 470), rnd.randint(300, 345)
        d.rectangle((x, y, x + 34, y + 7), fill=(170, 170, 170), outline=(90, 90, 90))
        d.rectangle((x - 8, y - 3, x, y + 10), fill=(150, 150, 150), outline=(90, 90, 90))
    d.rectangle((40, 20, 480, 104), fill=(250, 250, 250), outline=(0, 0, 0), width=2)
    d.text((54, 26), "M8 x 20 BOLT", font=font(BOLD, 30), fill=(0, 0, 0))
    d.text((54, 68), "STATION 3   ·   REFILL AT 200", font=font(MONO, 20), fill=(0, 0, 0))
    place(im, p, (W // 2, H // 2), 2)
    return finish(im)


def order_note() -> Image.Image:
    im = backdrop((210, 200, 186), (176, 166, 150))    # the office desk
    p, d = card(400, 400, (252, 236, 120), 3)
    lines = ["Sharma Motors", "200 housing covers", "Fri 11 Dec", "8% off  (ok w/ Kavita?)"]
    for i, t in enumerate(lines):
        d.text((32, 40 + i * 78), t, font=font(SERIF_I, 32 if i else 38), fill=(25, 35, 90))
    d.line((32, 92, 300, 96), fill=(25, 35, 90), width=2)
    place(im, p, (W // 2, H // 2), -6)
    return finish(im)


DRAW = {
    "dock-invoice-7719": lambda: invoice("7719", "SKF Distributors", "4500123", "Bearing 6205-2RS", "50", "Box"),
    "dock-damaged-boxes": damaged_boxes,
    "dock-invoice-7733": lambda: invoice("7733", "Sealmax", "4500131", "Main hydraulic seal", "10", "Piece"),
    "moulding-servo-plate": nameplate,
    "moulding-lockout-board": lockout_board,
    "line-1-torque-low": lambda: lcd_device((230, 120, 30), "TORQUE WRENCH  TW-20", [("UNIT", "N·m"), ("MODE", "PEAK")], big="4.2"),
    "line-1-torque-ok": lambda: lcd_device((230, 120, 30), "TORQUE WRENCH  TW-20", [("UNIT", "N·m"), ("MODE", "PEAK")], big="7.0"),
    "line-2-bin-m8": bin_label,
    "pump-house-vibration": lambda: lcd_device((60, 120, 190), "VIBRATION METER  ·  PUMP 7", [("VEL", "6.2 mm/s"), ("TEMP", "71 °C"), ("RMS", "10-1k Hz")]),
    "tank-gas-detector": lambda: lcd_device((245, 200, 30), "4-GAS DETECTOR  ·  TANK 2", [("O2", "20.8 %"), ("H2S", "0 ppm"), ("CO", "0 ppm"), ("LEL", "0 %")]),
    "tank-gas-low-o2": lambda: lcd_device((245, 200, 30), "4-GAS DETECTOR  ·  TANK 2", [("O2", "18.9 %"), ("H2S", "2 ppm"), ("CO", "0 ppm"), ("LEL", "0 %")], alarm=True),
    "office-order-note": order_note,
}


def main() -> None:
    WEB_DIR.mkdir(parents=True, exist_ok=True)
    missing = [s["id"] for s in SHOTS if s["id"] not in DRAW]
    if missing:
        sys.exit(f"no drawing for: {', '.join(missing)}")
    for s in SHOTS:
        out = WEB_DIR / f"{s['id']}.jpg"
        DRAW[s["id"]]().save(out, "JPEG", quality=82, optimize=True)
        print(f"{out.relative_to(ROOT)}  {out.stat().st_size // 1024} KB  {s['title']}")


if __name__ == "__main__":
    main()
