"""Compare exported rear mask apertures, placed LED centers, and the front map."""

import json
from math import dist, hypot
from pathlib import Path
import re
from xml.etree import ElementTree

from PIL import Image, ImageDraw
import pcbnew as pcb

from map_art import ASSETS, PPMM, px

ROOT = Path(__file__).resolve().parents[1]


def pair(point):
    return pcb.ToMM(point.x), pcb.ToMM(point.y)


def distance_to_segment(point, track):
    x, y = point
    ax, ay = pair(track.GetStart())
    bx, by = pair(track.GetEnd())
    dx, dy = bx-ax, by-ay
    fraction = max(0, min(1, ((x-ax)*dx + (y-ay)*dy)/(dx*dx + dy*dy)))
    return hypot(x-ax-fraction*dx, y-ay-fraction*dy) - pcb.ToMM(track.GetWidth())/2


def mask_polygons():
    svg = ElementTree.parse(ASSETS / "back_mask_registration.svg").getroot()
    for path in svg.iter("{http://www.w3.org/2000/svg}path"):
        if "fill-rule:evenodd" not in path.get("style", ""):
            continue
        pairs = re.findall(r"(-?\d+\.\d+),(-?\d+\.\d+)", path.get("d", ""))
        if not pairs:
            continue
        points = [(float(x), float(y)) for x, y in pairs]
        xs, ys = zip(*points)
        w, h = max(xs)-min(xs), max(ys)-min(ys)
        if abs(w-1.09) > 0.015 or abs(h-.73) > 0.015:
            continue
        center = ((min(xs)+max(xs))/2, (min(ys)+max(ys))/2)
        yield center, points


def main():
    board = pcb.LoadBoard(str(ROOT / "Kasumi_LightPCB.kicad_pcb"))
    targets = json.loads((ROOT / "led_coords.json").read_text(encoding="utf-8"))["leds"]
    fp = {item.GetReference(): item for item in board.GetFootprints()}
    assert all(item.GetLayer() == pcb.B_Cu for item in fp.values())
    assert board.GetCopperLayerCount() == 2
    assert abs(pcb.ToMM(board.GetDesignSettings().GetBoardThickness())-.8) < 1e-6
    assert len([zone for zone in board.Zones() if zone.GetIsRuleArea()]) == len(targets)
    assert all(zone.IsFilled() for zone in board.Zones() if not zone.GetIsRuleArea())
    tracks = [item for item in board.GetTracks() if not isinstance(item, pcb.PCB_VIA)]
    apertures = list(mask_polygons())
    assert len(apertures) == len(targets)

    def overlay_point(x, y):
        a, b = px(x, y)
        return a + PPMM, b + PPMM

    preview = Image.open(ASSETS / "preview_map.png").convert("RGBA")
    overlay = Image.new("RGBA", preview.size)
    draw = ImageDraw.Draw(overlay)
    stats = []
    for led in targets:
        target = tuple(led["mm"])
        ref = led["ref"]
        center = pair(fp[ref].GetPosition())
        shape_center, shape = min(apertures, key=lambda aperture: dist(target, aperture[0]))
        offset = max(dist(target, center), dist(target, shape_center))
        setback = min(distance_to_segment(target, track) for track in tracks) - 1.4
        assert offset < .001, (ref, offset)
        assert setback >= 1.50, (ref, setback)
        draw.polygon([overlay_point(*point) for point in shape],
                     fill=(0, 227, 222, 84), outline="#007f86", width=2)
        x, y = overlay_point(*shape_center)
        draw.line((x-7, y, x+7, y), fill="#007f86", width=2)
        draw.line((x, y-7, x, y+7), fill="#007f86", width=2)
        draw.point((x, y), fill="#d61e24")
        stats.append({"ref": ref, "target_mm": target, "pcb_footprint_center_mm": center,
                      "svg_mask_center_mm": [round(v, 4) for v in shape_center],
                      "offset_mm": round(offset, 4),
                      "track_edge_to_2p8mm_window_mm": round(setback, 4)})

    Image.alpha_composite(preview, overlay).convert("RGB").save(ASSETS / "registration_overlay.png")
    (ASSETS / "registration_check.json").write_text(
        json.dumps({"all_footprints_back": True, "results": stats}, indent=2) + "\n",
        encoding="utf-8")


if __name__ == "__main__":
    main()
