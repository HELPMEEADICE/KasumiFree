"""Check production plots and create aligned front, rear and registration proofs."""

import json
from math import atan2, degrees, dist
from pathlib import Path
import re
import sys
from xml.etree import ElementTree

from PIL import Image, ImageDraw, ImageFilter, ImageFont
import pcbnew as pcb
from shapely import make_valid, union_all
from shapely.geometry import LineString, Point, Polygon

from layout_optics import xy
from rev_c_art import (
    ASSETS, BAND_WIDTH, BOARD, COORDS, HOLE, HOLE_RADIUS, SETBACK, SILK_CLEAR, parts, source_to_board,
)
from rev_c_layout import BOARD_AREA, FIXED_RADIUS, PCB_FILE, POWER_WIDTH, SUPPLY, oriented_box


NS = "{http://www.w3.org/2000/svg}"
PAIR = re.compile(r"(-?\d+(?:\.\d+)?),(-?\d+(?:\.\d+)?)")
PPMM = 26
MARGIN = (55, 132)
BOARD_COLOR = "#fdfcf8"
INK = "#19191b"
TINT = "#f6e0cf"
RING_LINE = "#b16d48"
MASK = "#217c79"
TARGET = "#b83d29"


def mm(vector):
    return pcb.ToMM(vector.x), pcb.ToMM(vector.y)


def polygon(points, holes=()):
    raw = Polygon(points, holes)
    return raw if raw.is_valid else make_valid(raw)


def svg_regions(path):
    for node in ElementTree.parse(path).iter(NS+"path"):
        if "fill-rule:evenodd" not in node.get("style", ""):
            continue
        for segment in node.attrib["d"].split("Z"):
            points = [(float(x), float(y)) for x, y in PAIR.findall(segment)]
            if len(points) >= 3:
                yield from parts(polygon(points))


def polyset_shapes(polyset):
    def points(chain):
        return [mm(chain.CPoint(i)) for i in range(chain.PointCount())]
    for index in range(polyset.OutlineCount()):
        holes = [points(polyset.CHole(index, hole)) for hole in range(polyset.HoleCount(index))]
        yield from parts(polygon(points(polyset.COutline(index)), holes))


def outline_size(shape):
    edges = list(shape.minimum_rotated_rectangle.exterior.coords)
    return sorted((dist(edges[0], edges[1]), dist(edges[1], edges[2])))


def copper_distance(track, band, fixed):
    start, end = mm(track.GetStart()), mm(track.GetEnd())
    radius = (max(pcb.ToMM(track.GetWidth(layer)) for layer in (pcb.F_Cu, pcb.B_Cu))
              if isinstance(track, pcb.PCB_VIA) else pcb.ToMM(track.GetWidth()))/2
    geometry = Point(start) if start == end else LineString([start, end])
    ring = geometry.distance(band)-radius
    windows = min(geometry.distance(Point(item["mm"]))-radius-FIXED_RADIUS for item in fixed)
    return ring, windows


def verify(board, data, ink, mask_regions):
    fps = {fp.GetReference(): fp for fp in board.GetFootprints()}
    assert len(fps) == 50  # 22 LEDs + 26 resistors + J1 + H1
    assert all(fp.GetLayer() == pcb.B_Cu for fp in fps.values())
    assert pcb.ToMM(board.GetDesignSettings().GetBoardThickness()) == .8
    assert board.GetCopperLayerCount() == 2 and board.GetTitleBlock().GetRevision() == "C"
    for feature in ((491, 286), (492, 304), (503, 316)):
        assert ink.distance(Point(source_to_board(feature))) < .085, feature
    hole = next(iter(fps["H1"].Pads()))
    assert mm(hole.GetDrillSize()) == (3.2, 3.2) and hole.GetAttribute() == pcb.PAD_ATTRIB_NPTH
    assert xy(fps["H1"]) == HOLE
    path = LineString(data["path_mm"])
    assert path.is_ring and len(data["leds"]) == 16
    band = path.buffer(BAND_WIDTH/2, quad_segs=12)
    rules = {z.GetZoneName(): z for z in board.Zones() if z.GetIsRuleArea()}
    ring = rules["Character contour optical band, 3.0 mm"]
    assert ring.GetDoNotAllowZoneFills()
    assert all(z.GetDoNotAllowTracks() and z.GetDoNotAllowVias()
               and z.IsOnLayer(pcb.F_Cu) and z.IsOnLayer(pcb.B_Cu) for z in rules.values())
    rule_band = union_all(list(polyset_shapes(ring.Outline())))
    assert band.symmetric_difference(rule_band).area < .002
    for z in (z for z in board.Zones() if not z.GetIsRuleArea()):
        assert z.IsFilled()
        filled = union_all(list(polyset_shapes(z.GetFilledPolysList(z.GetLayer()))))
        assert filled.intersection(band.buffer(-.015)).area < .0005

    tracks = list(board.GetTracks())
    rails = [track for track in tracks if type(track) is pcb.PCB_TRACK and track.GetLayer() == pcb.F_Cu
             and track.GetNetname() in SUPPLY.values()]
    assert len(rails) > 20 and min(pcb.ToMM(t.GetWidth()) for t in rails) >= POWER_WIDTH
    setback = list(zip(*(copper_distance(t, band, data["fixed_leds"]) for t in tracks)))
    minimum = [min(values) for values in setback]
    assert min(minimum) >= SETBACK, minimum

    possible_masks = []
    for shape in mask_regions:
        if not .69 < shape.area < .82:
            continue
        short, long = outline_size(shape)
        if abs(short-.73) < .015 and abs(long-1.09) < .015:
            possible_masks.append((shape, (long, short)))
    assert len(possible_masks) == 22, len(possible_masks)

    results, apertures = [], {}
    for index, item in enumerate(data["fixed_leds"] + data["leds"]):
        ref = item["ref"]
        fp = fps[ref]
        fixed = index < 6
        target = tuple(item["mm"]) if fixed else (item["x"], item["y"])
        if fixed:
            clear = ink.distance(Point(target))
            assert clear >= SILK_CLEAR, (ref, clear)
        else:
            assert path.distance(Point(target)) <= .00001
            s = item["arc_length_mm"]
            a, b = (path.interpolate((s+d) % path.length) for d in (-.60, .60))
            tangent = degrees(atan2(a.y-b.y, b.x-a.x))
            same_axis = (item["angle"]-tangent+90) % 180-90
            assert abs(same_axis) < .006
            assert abs((fp.GetOrientationDegrees()-item["angle"]+180) % 360-180) < .00001
        r = fps[f"R{index+1}" if fixed else item["resistor"]]
        assert r.GetValue() == ("390R" if fixed else "510R")
        anode = f"Net-({ref}-A)"
        assert {pad.GetNetname() for pad in r.Pads()} == {anode, next(
            pad.GetNetname() for pad in r.Pads() if pad.GetNumber() == "1")}
        assert next(pad.GetNetname() for pad in r.Pads() if pad.GetNumber() == "1") in SUPPLY.values()
        assert all(pad.GetNetname() == anode for pad in fp.Pads() if pad.GetNumber() == "2")
        window, size = min(possible_masks, key=lambda pair: pair[0].distance(Point(target)))
        possible_masks.remove((window, size))
        mask_center = (window.centroid.x, window.centroid.y)
        position_error = dist(xy(fp), target)
        mask_error = dist(mask_center, target)
        assert position_error < .000002 and mask_error < .001, (ref, position_error, mask_error)
        apertures[ref] = window
        result = {
            "ref": ref, "target_mm": target, "footprint_mm": xy(fp),
            "back_mask_center_mm": [round(x, 5) for x in mask_center],
            "back_mask_size_mm": [round(x, 4) for x in size], "mask_offset_mm": round(mask_error, 6),
        }
        if fixed:
            result["front_ink_free_radius_mm"] = round(clear, 4)
        results.append(result)
    arc = [item["arc_length_mm"] for item in data["leds"]]
    assert all(abs(((b-a) % path.length)-data["pitch_mm"]) < .0001
               for a, b in zip(arc, arc[1:]+arc[:1]))
    summary = {"revision": "C", "contour_sampling_pitch_mm": data["pitch_mm"],
               "min_track_via_to_contour_band_mm": round(minimum[0], 4),
               "min_track_via_to_fixed_optics_mm": round(minimum[1], 4),
               "minimum_power_trunk_mm": POWER_WIDTH,
               "vias": sum(isinstance(t, pcb.PCB_VIA) for t in tracks),
               "max_mask_offset_mm": max(item["mask_offset_mm"] for item in results),
               "results": results}
    return band, apertures, summary


def painter(image, reverse=False):
    draw = ImageDraw.Draw(image)

    def pixel(point):
        x, y = point
        return (round((BOARD[0]-x if reverse else x)*PPMM)+MARGIN[0],
                round(y*PPMM)+MARGIN[1])

    def shape(geometry, color, background=BOARD_COLOR, outline=None):
        # Independent ink islands can sit inside a larger polygon's white holes.
        for part in sorted(parts(geometry), key=lambda p: Polygon(p.exterior).area, reverse=True):
            draw.polygon([pixel(v) for v in part.exterior.coords], fill=color, outline=outline)
            for hole in part.interiors:
                draw.polygon([pixel(v) for v in hole.coords], fill=background, outline=outline)

    return draw, pixel, shape


def font(size):
    return ImageFont.load_default(size=size)


def canvas(side, subtitle, reverse=False):
    width = BOARD[0]*PPMM+2*MARGIN[0]
    height = BOARD[1]*PPMM+MARGIN[1]+118
    image = Image.new("RGB", (width, height), "#eeece7")
    shadow = Image.new("L", image.size)
    _, _, shape = painter(shadow, reverse)
    shape(BOARD_AREA, 110, 0)
    image.paste("#716b62", (0, 8, width, height+8), shadow.filter(ImageFilter.GaussianBlur(14)))
    draw, _, shape = painter(image, reverse)
    shape(BOARD_AREA, BOARD_COLOR, outline="#ada8a1")
    draw.text((MARGIN[0], 25), "Kasumi LightPCB", fill=INK, font=font(46))
    draw.text((width-MARGIN[0], 31), side, anchor="ra", fill=INK, font=font(32))
    draw.text((MARGIN[0], 84), subtitle, fill="#625e58", font=font(24))
    return image


def render(board, data, band, faces, apertures):
    front_ink, back_ink, mask = faces
    hole = Point(HOLE).buffer(HOLE_RADIUS, quad_segs=32)
    front = canvas("REV C  /  FRONT", "Black F.SilkS on white solder mask")
    _, _, shape = painter(front)
    shape(front_ink, INK)
    shape(hole, "#c4c0b9", outline="#77736e")
    front.save(ASSETS / "front_revC.png", optimize=True)
    face = front.crop((MARGIN[0]+22*PPMM, MARGIN[1]+8*PPMM,
                       MARGIN[0]+37*PPMM, MARGIN[1]+22*PPMM))
    face.save(ASSETS / "face_detail_revC.png", optimize=True)

    rear = canvas("REV C  /  REAR", "Rear assembly view · horizontally mirrored", reverse=True)
    draw, pixel, shape = painter(rear, reverse=True)
    shape(band, TINT, outline=RING_LINE)
    shape(back_ink, INK)
    shape(mask, "#c9a165", outline="#a7804c")
    for fp in board.GetFootprints():
        ref = fp.GetReference()
        if ref.startswith("D"):
            # Translucent package outline retains visibility of the real mask window.
            body = oriented_box(xy(fp), fp.GetOrientationDegrees(), (-1.12, -.47, 1.12, .47))
            draw.line([pixel(v) for v in body.exterior.coords], fill="#493b66", width=3)
            shape(apertures[ref], "#c7e3df", outline=MASK)
        if ref.startswith("R"):
            half = (3.15, 1.60) if ref in ("R25", "R26") else (.8, .413)
            body = oriented_box(xy(fp), fp.GetOrientationDegrees(),
                                (-half[0], -half[1], half[0], half[1]))
            draw.line([pixel(v) for v in body.exterior.coords], fill="#4c4950", width=3)
    shape(hole, "#c4c0b9", outline="#77736e")
    y = rear.height-76
    draw.text((MARGIN[0], y), "3.0 mm optical band", fill=RING_LINE, font=font(27))
    draw.text((MARGIN[0]+360, y), "B.Mask optical windows", fill=MASK, font=font(27))
    draw.text((MARGIN[0]+790, y), "Package outline", fill="#493b66", font=font(27))
    rear.save(ASSETS / "back_revC.png", optimize=True)

    overlay = canvas("REV C  /  REGISTRATION", "Front-view coordinates · rear openings projected through")
    draw, pixel, shape = painter(overlay)
    shape(band, TINT, outline=RING_LINE)
    shape(front_ink.intersection(band), INK, TINT)
    shape(front_ink.difference(band), INK)
    shape(hole, "#c4c0b9", outline="#77736e")
    for item in data["fixed_leds"] + data["leds"]:
        ref = item["ref"]
        center = item.get("mm", (item.get("x"), item.get("y")))
        shape(apertures[ref], "#c7e3df", outline=MASK)
        x, y = pixel(center)
        draw.line((x-6, y, x+6, y), fill=TARGET, width=2)
        draw.line((x, y-6, x, y+6), fill=TARGET, width=2)
        if "mm" in item:
            r = .75*PPMM
            draw.ellipse((x-r, y-r, x+r, y+r), outline=MASK, width=2)
        else:
            draw.text((x+14, y-16), ref, fill=INK, stroke_width=2, stroke_fill=BOARD_COLOR, font=font(24))
    y = overlay.height-76
    draw.text((MARGIN[0], y), "3.0 mm optical band", fill=RING_LINE, font=font(27))
    draw.text((MARGIN[0]+360, y), "B.Mask apertures / 1.5 mm dia. silk clearance", fill=MASK, font=font(27))
    draw.text((MARGIN[0]+1020, y), "LED targets", fill=TARGET, font=font(27))
    overlay.save(ASSETS / "registration_overlay_revC.png", optimize=True)


def main(plot_dir):
    data = json.loads(COORDS.read_text(encoding="utf-8"))
    plots = [list(svg_regions(plot_dir / f"Kasumi_LightPCB-{layer}.svg"))
             for layer in ("F_Silkscreen", "B_Silkscreen", "B_Mask")]
    ink, back, mask = (union_all(regions) for regions in plots)
    assert ink.area > 350 and back.area > 20 and mask.area > 85
    board = pcb.LoadBoard(str(PCB_FILE))
    band, apertures, summary = verify(board, data, ink, plots[2])
    render(board, data, band, (ink, back, mask), apertures)
    (ASSETS / "registration_check_revC.json").write_text(
        json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print({name: value for name, value in summary.items() if name != "results"})


if __name__ == "__main__":
    main(Path(sys.argv[1]))
