"""Map the official character render onto the PCB and prepare front UV artwork."""

import json
from math import cos, pi, sin
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "assets"
SOURCE = (
    "https://bang-dream-gbp-en.bushiroad.com/wordpress/wp-content/themes/"
    "bang-dream_gbp/character-2025/assets/images/common/poppinparty/"
    "s3/img_toyama-kasumi_1.png"
)
BOARD = (70, 95)
CORNER = 4
HOLE = (35, 4, 3.2)
SCALE = 0.071
ORIGIN = (-6.038, -4.008)
PPMM = 24


def board_point(x, y):
    return [round(o + SCALE * v, 3) for o, v in zip(ORIGIN, (x, y))]


def points():
    eyes = [("eye_left_in_front_view", (479.5, 265.5)),
            ("eye_right_in_front_view", (536.0, 271.0))]
    stars = [("upper_left_star", (8.5, 24.0)), ("upper_right_star", (60, 17)),
             ("lower_left_star", (13, 67)), ("lower_right_star", (61, 70))]
    return [
        {"ref": f"D{i}", "target": label, "mm": board_point(*p) if i <= 2 else list(p),
         "source_pixel": list(p) if i <= 2 else None,
         "print_star_diameter_mm": 0.95 if i <= 2 else 2.8}
        for i, (label, p) in enumerate(eyes + stars, 1)
    ]


def px(x, y):
    return round(x * PPMM), round(y * PPMM)


def box(x, y, r):
    return (*px(x-r, y-r), *px(x+r, y+r))


def star(draw, x, y, radius, fill, outline=None):
    vertices = []
    for i in range(8):
        a = i * pi / 4
        r = radius if i % 2 == 0 else radius * 0.28
        vertices.append(px(x + r*cos(a), y + r*sin(a)))
    draw.polygon(vertices, fill=fill, outline=outline)


def create_print(leds):
    size = px(*BOARD)
    art = Image.new("RGBA", size)
    draw = ImageDraw.Draw(art)
    draw.rounded_rectangle((*px(0.8, 0.8), *px(69.2, 94.2)), radius=round(3.25 * PPMM),
                           fill="#fff0e8")
    for y in range(PPMM * 2, PPMM * 93):
        t = y / (95 * PPMM)
        draw.line((PPMM * 2, y, PPMM * 68, y),
                  fill=(255 - round(4*t), 244 - round(18*t), 239 - round(15*t), 255))
    draw.rounded_rectangle((*px(2.3, 2.3), *px(67.7, 92.7)), radius=round(2.1*PPMM),
                           outline="#dc9a8b", width=2)
    for x, y, r in [(9, 10.5, .6), (13, 27, .39), (6, 28.4, .35), (63.6, 20.1, .45),
                    (65, 9.2, .58), (8.5, 57, .6), (16.1, 70.3, .55),
                    (63.2, 74.5, .46), (59, 82.8, .7), (9.1, 83, .7),
                    (54.3, 12.3, .4)]:
        star(draw, x, y, r, "#dc9386")

    render = Image.open(ASSETS / "kasumi_ref.png").convert("RGBA")
    # Inverse transform keeps the to-scale source pixel positions aligned with KiCad.
    factor = 1 / (SCALE * PPMM)
    render = render.transform(size, Image.Transform.AFFINE,
                              (factor, 0, -ORIGIN[0]/SCALE, 0, factor, -ORIGIN[1]/SCALE),
                              resample=Image.Resampling.BICUBIC)
    art.alpha_composite(render)
    draw = ImageDraw.Draw(art)
    for item in leds:
        x, y = item["mm"]
        r = item["print_star_diameter_mm"] / 2
        if item["source_pixel"] is None:
            star(draw, x, y, r + .6, "#ffad8a", "#db796d")
        star(draw, x, y, r, (0, 0, 0, 0))
    draw.ellipse(box(*HOLE[:2], 2.25), fill=(0, 0, 0, 0))
    art.save(ASSETS / "front_uv_70x95mm.png", dpi=(PPMM * 25.4, PPMM * 25.4))
    return art


def preview(art, leds):
    margin = PPMM
    canvas = Image.new("RGBA", (art.width + 2*margin, art.height + 2*margin), "#fffafa")
    canvas.alpha_composite(art, (margin, margin))
    markings = Image.new("RGBA", art.size)
    grid = ImageDraw.Draw(markings)
    font = ImageFont.load_default(size=24)
    for axis, lim in enumerate(BOARD):
        for tick in range(5, lim, 5):
            n = tick * PPMM
            ends = (n, 0, n, art.height) if axis == 0 else (0, n, art.width, n)
            grid.line(ends, fill=(32, 23, 40, 47), width=1)
            grid.text((n+3, 4) if axis == 0 else (5, n+1), str(tick),
                      font=font, fill="#694d57", stroke_width=1, stroke_fill="#fff9f7")
    grid.rounded_rectangle((0, 0, art.width-1, art.height-1), radius=CORNER*PPMM,
                           outline="#744c5a", width=3)
    grid.ellipse(box(*HOLE[:2], HOLE[2]/2), outline="#744c5a", width=2)
    for led in leds:
        x, y = led["mm"]
        grid.ellipse(box(x, y, 1.4), outline="#b82c25", width=2)
        grid.ellipse(box(x, y, .16), fill="#ec1f21")
        grid.text(px(x + 1.55, y - 1.6), led["ref"], font=font,
                  fill="#951e1a", stroke_width=2, stroke_fill="white")
    canvas.alpha_composite(markings, (margin, margin))
    canvas.convert("RGB").save(ASSETS / "preview_map.png")


if __name__ == "__main__":
    leds = points()
    (ROOT / "led_coords.json").write_text(json.dumps({
        "unit": "mm", "view": "front", "origin": "Edge.Cuts upper-left, +X right +Y down",
        "board_mm": BOARD, "corner_radius_mm": CORNER,
        "lanyard_npth": {"mm": HOLE[:2], "diameter_mm": HOLE[2]},
        "artwork": {
            "source": SOURCE, "character_reference_number": 5,
            "source_size_px": [1100, 1400], "mm_per_source_pixel": SCALE,
            "source_pixel_origin_mm": ORIGIN,
        },
        "leds": leds,
    }, indent=2) + "\n", encoding="utf-8")
    preview(create_print(leds), leds)
