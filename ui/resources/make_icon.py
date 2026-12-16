"""Regenerate the SANS Sequencer application icon (needs Pillow; not needed at run time).

    python -m sans_sequencer.ui.resources.make_icon

Draws a SANS detector image -- concentric scattering rings around a beam stop --
with an orange "play" badge for the sequencer, and writes PNGs at the usual icon
sizes plus a multi-resolution .ico for the Windows taskbar.
"""
from __future__ import annotations

import math
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

HERE = Path(__file__).resolve().parent
SIZES = (16, 24, 32, 48, 64, 128, 256, 512)
S = 1024  # master canvas size


def _lerp(a, b, t):
    return tuple(int(round(x + (y - x) * t)) for x, y in zip(a, b))


def draw_master() -> Image.Image:
    # background: rounded square with a vertical navy gradient
    grad = Image.new("RGBA", (S, S))
    top, bottom = (24, 52, 102), (8, 20, 48)
    gd = ImageDraw.Draw(grad)
    for y in range(S):
        gd.line([(0, y), (S, y)], fill=_lerp(top, bottom, y / (S - 1)) + (255,))
    mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(mask).rounded_rectangle([24, 24, S - 24, S - 24], radius=200, fill=255)
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    img.paste(grad, (0, 0), mask)

    # scattering rings (glow layer + crisp layer), clipped to the rounded square
    cx, cy = 470, 470
    rings = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    rd = ImageDraw.Draw(rings)
    inner, outer = (120, 240, 255), (40, 120, 220)
    radii = (120, 200, 290, 390, 500)
    widths = (34, 30, 26, 22, 18)
    for i, (r, w) in enumerate(zip(radii, widths)):
        t = i / (len(radii) - 1)
        alpha = int(255 - 120 * t)
        rd.ellipse([cx - r, cy - r, cx + r, cy + r], outline=_lerp(inner, outer, t) + (alpha,), width=w)
    glow = rings.filter(ImageFilter.GaussianBlur(18))
    for layer in (glow, rings):
        clipped = Image.new("RGBA", (S, S), (0, 0, 0, 0))
        clipped.paste(layer, (0, 0), mask)
        img = Image.alpha_composite(img, clipped)

    d = ImageDraw.Draw(img)
    # beam stop
    r = 62
    d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=(10, 16, 30, 255), outline=(200, 230, 255, 255), width=10)

    # sequencer badge: orange disc with a white play triangle
    bx, by, br = 760, 760, 190
    shadow = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    ImageDraw.Draw(shadow).ellipse([bx - br, by - br + 16, bx + br, by + br + 16], fill=(0, 0, 0, 140))
    img = Image.alpha_composite(img, shadow.filter(ImageFilter.GaussianBlur(14)))
    d = ImageDraw.Draw(img)
    d.ellipse([bx - br, by - br, bx + br, by + br], fill=(245, 140, 30, 255), outline=(255, 255, 255, 255), width=18)
    tri_r = 98
    pts = [
        (bx + tri_r * math.cos(a) + 18, by + tri_r * math.sin(a))
        for a in (0.0, 2 * math.pi / 3, 4 * math.pi / 3)
    ]
    d.polygon(pts, fill=(255, 255, 255, 255))
    return img


def main() -> None:
    master = draw_master()
    for size in SIZES:
        master.resize((size, size), Image.LANCZOS).save(HERE / f"sans_sequencer_{size}.png")
    master.resize((256, 256), Image.LANCZOS).save(
        HERE / "sans_sequencer.ico", sizes=[(s, s) for s in SIZES if s <= 256]
    )
    print(f"icons written to {HERE}")


if __name__ == "__main__":
    main()
