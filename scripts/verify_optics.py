"""Compare exported rear mask apertures, placed LED centers, and the front map."""

import json
from math import dist, hypot
from pathlib import Path
import re
from xml.etree import ElementTree

from PIL import Image, ImageDraw
import pcbnew as pcb

from layout_optics import RIM_INNER, RIM_OUTER, WINDOW_RADIUS, rim_profile
from map_art import ASSETS, PPMM, RIM_NO_INK, RING_CENTER, TRACK_SETBACK, USB_GAP, edge_distance, preview, px

ROOT = Path(__file__).resolve().parents[1]


def pair(point):
    return pcb.ToMM(point.x), pcb.ToMM(point.y)


def copper_radius(item):
    if isinstance(item, pcb.PCB_VIA):
        return pcb.ToMM(max(item.GetWidth(layer) for layer in (pcb.F_Cu, pcb.B_Cu)))/2
    return pcb.ToMM(item.GetWidth())/2


def distance_to_segment(point, track):
    x, y = point
    ax, ay = pair(track.GetStart())
    bx, by = pair(track.GetEnd())
    dx, dy = bx-ax, by-ay
    fraction = 0 if (dx, dy) == (0, 0) else max(
        0, min(1, ((x-ax)*dx + (y-ay)*dy)/(dx*dx + dy*dy))
    )
    return hypot(x-ax-fraction*dx, y-ay-fraction*dy) - copper_radius(track)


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
        short, long = sorted((max(xs)-min(xs), max(ys)-min(ys)))
        if abs(long-1.09) > 0.015 or abs(short-.73) > 0.015:
            continue
        center = ((min(xs)+max(xs))/2, (min(ys)+max(ys))/2)
        yield center, points, (long, short)


def rim_track_setback(item):
    ends = (pair(item.GetStart()), pair(item.GetEnd()))
    radius = copper_radius(item)
    clearance = min(edge_distance(*point) for point in ends) - RIM_INNER - radius
    if clearance < TRACK_SETBACK:
        # A USB fanout only counts as inside the gap if the entire trace is
        # also set back from both ends of the optical band.
        left, right = USB_GAP
        assert min(y for _, y in ends) >= 85, ends
        clearance = min(min(x-left, right-x) for x, _ in ends) - radius
    assert clearance >= TRACK_SETBACK, (ends, clearance)
    return clearance


def main():
    board = pcb.LoadBoard(str(ROOT / "Kasumi_LightPCB.kicad_pcb"))
    targets = json.loads((ROOT / "led_coords.json").read_text(encoding="utf-8"))["leds"]
    fp = {item.GetReference(): item for item in board.GetFootprints()}
    assert all(item.GetLayer() == pcb.B_Cu for item in fp.values())
    assert board.GetCopperLayerCount() == 2
    assert abs(pcb.ToMM(board.GetDesignSettings().GetBoardThickness())-.8) < 1e-6
    assert board.GetTitleBlock().GetRevision() == "B"
    hole = next(iter(fp["H1"].Pads()))
    assert pair(hole.GetDrillSize()) == (3.2, 3.2) and hole.GetAttribute() == pcb.PAD_ATTRIB_NPTH
    rules = {zone.GetZoneName(): zone for zone in board.Zones() if zone.GetIsRuleArea()}
    ring = rules["Perimeter optical band (3.0 mm)"]
    assert ring.GetDoNotAllowZoneFills()
    assert len(rules) == 8
    assert all(zone.GetDoNotAllowTracks() and zone.GetDoNotAllowVias()
               and zone.IsOnLayer(pcb.F_Cu) and zone.IsOnLayer(pcb.B_Cu)
               for zone in rules.values())
    assert all(zone.IsFilled() for zone in board.Zones() if not zone.GetIsRuleArea())
    tracks = list(board.GetTracks())
    ring_setback = min(rim_track_setback(track) for track in tracks)
    apertures = list(mask_polygons())
    assert len(apertures) == len(targets)

    def overlay_point(x, y):
        a, b = px(x, y)
        return a + PPMM, b + PPMM

    art = Image.open(ASSETS / "front_uv_70x95mm_revB.png").convert("RGBA")
    alpha = art.getchannel("A")
    w, h = art.size
    rim = round(RIM_NO_INK*PPMM)
    assert all(alpha.crop(box).getextrema() == (0, 0)
               for box in ((0, 0, w, rim), (0, h-rim, w, h),
                           (0, 0, rim, h), (w-rim, 0, w, h)))
    base = preview(art, targets)
    overlay = Image.new("RGBA", base.size)
    draw = ImageDraw.Draw(overlay)
    rim_band = rim_profile(RIM_OUTER) + rim_profile(RIM_INNER)[::-1]
    draw.polygon([overlay_point(*point) for point in rim_band], fill=(255, 85, 34, 41))
    draw.line([overlay_point(*point) for point in (*rim_band, rim_band[0])],
              fill=(191, 73, 37, 170), width=2)
    stats = []
    for led in targets:
        target = tuple(led["mm"])
        ref = led["ref"]
        center = pair(fp[ref].GetPosition())
        nearest = min(apertures, key=lambda aperture: dist(target, aperture[0]))
        shape_center, shape, size = nearest
        apertures.remove(nearest)
        offset = max(dist(target, center), dist(target, shape_center))
        assert offset < .001, (ref, offset)
        assert alpha.getpixel(px(*target)) == 0, ref
        if led["group"] == "edge":
            assert edge_distance(*target) == RING_CENTER
            resistor = fp[led["resistor"]]
            assert resistor.GetValue() == "510R"
        else:
            resistor = fp["R" + ref[1:]]
            assert resistor.GetValue() == "390R"
        r_nets = {pad.GetNumber(): pad.GetNetname() for pad in resistor.Pads()}
        d_nets = {pad.GetNumber(): pad.GetNetname() for pad in fp[ref].Pads()}
        assert r_nets == {"1": "/VBUS_5V", "2": f"Net-({ref}-A)"}
        assert d_nets == {"1": "/GND", "2": r_nets["2"]}
        draw.polygon([overlay_point(*point) for point in shape],
                     fill=(0, 227, 222, 84), outline="#007f86", width=2)
        x, y = overlay_point(*shape_center)
        draw.line((x-7, y, x+7, y), fill="#007f86", width=2)
        draw.line((x, y-7, x, y+7), fill="#007f86", width=2)
        draw.point((x, y), fill="#d61e24")
        result = {"ref": ref, "group": led["group"], "target_mm": target,
                  "pcb_footprint_center_mm": center, "svg_mask_size_mm": [round(v, 4) for v in size],
                  "svg_mask_center_mm": [round(v, 4) for v in shape_center],
                  "offset_mm": round(offset, 4)}
        if led["group"] == "character":
            setback = min(distance_to_segment(target, track) for track in tracks) - WINDOW_RADIUS
            assert setback >= TRACK_SETBACK, (ref, setback)
            result["track_edge_to_2p8mm_window_mm"] = round(setback, 4)
        stats.append(result)

    Image.alpha_composite(base, overlay).convert("RGB").save(ASSETS / "registration_overlay_revB.png")
    (ASSETS / "registration_check.json").write_text(
        json.dumps({"revision": "B", "all_footprints_back": True, "no_uv_ink_on_outer_mm": RIM_NO_INK,
                    "minimum_track_or_via_setback_to_ring_mm": round(ring_setback, 4),
                    "results": stats}, indent=2) + "\n",
        encoding="utf-8")


if __name__ == "__main__":
    main()
