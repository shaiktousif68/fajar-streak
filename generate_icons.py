"""Generate PWA icons for Fajr Streak.

Run once from the project root:
    python generate_icons.py

Outputs into static/icons/:
    icon-192.png, icon-512.png, maskable-512.png,
    apple-touch-icon.png (180), favicon.ico (32/48/64)
"""

import os

from PIL import Image, ImageDraw

OUT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static", "icons")

GOLD = (212, 175, 55, 255)
GOLD_LIGHT = (240, 213, 133, 255)
DARK = (6, 20, 14, 255)
BG_TOP = (6, 24, 16)
BG_BOTTOM = (14, 58, 40)


def make_icon(size, maskable=False):
    """Draw one icon. maskable keeps full-bleed background with content inset."""
    s = size
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)

    # --- background: vertical emerald gradient --------------------------------
    for y in range(s):
        t = y / s
        col = tuple(int(BG_TOP[i] + (BG_BOTTOM[i] - BG_TOP[i]) * t) for i in range(3))
        d.line([(0, y), (s, y)], fill=col + (255,))

    if not maskable:
        # rounded corners for regular icons
        mask = Image.new("L", (s, s), 0)
        ImageDraw.Draw(mask).rounded_rectangle([0, 0, s - 1, s - 1], radius=int(s * 0.22), fill=255)
        img.putalpha(mask)
        d = ImageDraw.Draw(img)

    # --- content --------------------------------------------------------------
    # Margin for safe zone (maskable needs ~20% inset; regular uses ~8%)
    m = s * (0.20 if maskable else 0.08)
    x0, x1, y0, y1 = m, s - m, m, s - m
    cw, ch = x1 - x0, y1 - y0
    cx = s / 2

    # subtle inner ring
    ring = max(3, int(s * 0.02))
    d.rounded_rectangle([x0 + ring, y0 + ring, x1 - ring, y1 - ring],
                        radius=int(s * 0.10), outline=(212, 175, 55, 70), width=ring)

    # minarets (thin towers on both sides)
    tw = cw * 0.075
    for mx in (x0 + cw * 0.13, x1 - cw * 0.13):
        d.rounded_rectangle([mx - tw / 2, y0 + ch * 0.34, mx + tw / 2, y0 + ch * 0.78],
                            radius=tw / 2, fill=GOLD)
        # minaret finial
        d.ellipse([mx - tw * 0.8, y0 + ch * 0.27, mx + tw * 0.8, y0 + ch * 0.43], fill=GOLD_LIGHT)
        d.line([(mx, y0 + ch * 0.24), (mx, y0 + ch * 0.31)], fill=GOLD_LIGHT, width=int(max(2, tw / 4)))

    # base beam
    beam_y = y0 + ch * 0.78
    beam_h = ch * 0.06
    d.rounded_rectangle([x0 + cw * 0.20, beam_y, x1 - cw * 0.20, beam_y + beam_h],
                        radius=int(beam_h / 2), fill=GOLD)

    # main dome
    dome_l, dome_r = x0 + cw * 0.24, x1 - cw * 0.24
    dome_top, dome_bot = y0 + ch * 0.08, y0 + ch * 0.52
    d.pieslice([dome_l, dome_top, dome_r, dome_bot * 1.55], 180, 360, fill=GOLD)

    # crescent on the dome
    cr = cw * 0.11
    d.ellipse([cx - cr * 1.25, dome_top - cr * 0.35, cx + cr * 0.45, dome_top + cr * 1.15],
              fill=GOLD_LIGHT)
    d.ellipse([cx - cr * 0.95, dome_top - cr * 0.05, cx + cr * 0.75, dome_top + cr * 1.45],
              fill=(6, 20, 14, 255))

    # arched doorway
    door_w = cw * 0.22
    door_top = y0 + ch * 0.60
    d.rounded_rectangle([cx - door_w / 2, door_top, cx + door_w / 2, beam_y],
                        radius=int(door_w / 2), fill=DARK, outline=GOLD, width=max(2, int(s * 0.012)))

    return img


def main():
    os.makedirs(OUT_DIR, exist_ok=True)

    sizes = [
        ("icon-192.png", 192, False),
        ("icon-512.png", 512, False),
        ("maskable-512.png", 512, True),
        ("apple-touch-icon.png", 180, False),
    ]
    for name, size, maskable in sizes:
        img = make_icon(size, maskable=maskable)
        img.save(os.path.join(OUT_DIR, name))
        print(f"created {name} ({size}x{size})")

    # favicon.ico (32 / 48 / 64)
    fav = make_icon(64, maskable=False)
    fav.save(os.path.join(OUT_DIR, "favicon.ico"), sizes=[(32, 32), (48, 48), (64, 64)])
    print("created favicon.ico")


if __name__ == "__main__":
    main()
