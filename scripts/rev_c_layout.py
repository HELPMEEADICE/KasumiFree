"""Generate the Rev C PCB relative to the preserved Rev B registration."""

from collections import defaultdict
from dataclasses import dataclass
from math import atan2, cos, degrees, hypot, radians, sin
from pathlib import Path
import re

import pcbnew as pcb
from shapely.affinity import rotate, translate
from shapely.geometry import LineString, Point, Polygon, box
from shapely.ops import unary_union

from layout_optics import route, vector, via, xy
from rev_c_art import (
    BAND_WIDTH, BOARD, HOLE, HOLE_RADIUS, ROOT, SETBACK, artwork_vectors, contour_path,
    parts, read_fixed_leds, reference, sample_path, write_map,
)
from rev_c_rails import rail_paths
from wire_schematic import EDGE_FOOTPRINT, SCHEMATIC, branch_symbol, label, note, uid, wire


PCB_FILE = ROOT / "Kasumi_LightPCB.kicad_pcb"
POWER_WIDTH = 0.60
FIXED_RADIUS = 1.40
COPPER_LAYERS = (pcb.F_Cu, pcb.B_Cu)
SUPPLY = {False: "/VBUS_5V", True: "/INNER_5V"}
GROUND = {False: "/GND", True: "/INNER_GND"}
CONNECTOR = box(29.10, 88.22, 40.90, 96.0)
BOARD_AREA = box(4, 4, BOARD[0]-4, BOARD[1]-4).buffer(4, quad_segs=24)
RESISTORS = next(parent / "share/kicad/footprints/Resistor_SMD.pretty"
                 for parent in Path(pcb.__file__).resolve().parents
                 if (parent / "share/kicad/footprints/Resistor_SMD.pretty").is_dir())


def shift(at, direction, amount):
    return tuple(x+dx*amount for x, dx in zip(at, direction))


def axes(angle):
    a = radians(angle)
    return (cos(a), -sin(a)), (sin(a), cos(a))


def oriented_box(at, angle, rect):
    return translate(rotate(box(*rect), -angle, origin=(0, 0)), *at)


def point_at(path, s):
    return tuple(path.interpolate(s % path.length).coords[0])


@dataclass
class Branch:
    led: dict
    inner: bool
    anode_end: tuple
    cathode_via: tuple
    resistor_at: tuple
    resistor_angle: float
    feed_at: tuple
    courtyard: Polygon
    score: float


def fixed_branch(item):
    at = tuple(item["mm"])
    angle = -124 if item["ref"] == "D3" else -90
    axis, _ = axes(angle)
    return at, angle, axis


def fixed_clearance(item):
    at, angle, axis = fixed_branch(item)
    copper = [
        oriented_box(at, angle, (-3.23, -.72, 3.23, .72)),
        oriented_box(shift(at, axis, 5.25), angle, (-1.48, -.73, 1.48, .73)),
        Point(shift(at, axis, 7.05)).buffer(.30),
    ]
    if item["ref"] != "D1":
        copper.append(Point(shift(at, axis, -3.65)).buffer(.30))
    return unary_union(copper).buffer(.25)


def branch_candidate(led, interior, keep, fixed_obstacle, rail_areas):
    at = (led["x"], led["y"])
    for angle in (led["angle"], (led["angle"]+360) % 360-180):
        tangent, normal = axes(angle)
        inner = interior.covers(Point(shift(at, normal, 2.0)))
        accessible = rail_areas[inner]
        cathode = shift(shift(at, tangent, -.785), normal, 4.24)
        anode = shift(shift(at, tangent, .785), normal, 4.21)
        body = oriented_box(at, angle, (-1.37, -.72, 1.37, 4.73))
        if (not BOARD_AREA.buffer(-.1).covers(body) or body.intersects(fixed_obstacle)
                or not accessible.covers(Point(cathode))
                or Point(anode).distance(keep) < .16):
            continue
        for relative in (0, 28, -28, 52, -52, 75, -75, 105, -105):
            theta = degrees(atan2(normal[1], -normal[0]))+relative
            axis, _ = axes(theta)
            forward = (-axis[0], -axis[1])
            for spacing in (2.30, 2.72, 3.24):
                resistor = shift(anode, forward, spacing)
                pad2 = shift(resistor, axis, .825)
                pad1 = shift(resistor, axis, -.825)
                feed = shift(pad1, forward, .91)
                footprint = oriented_box(resistor, theta, (-1.48, -.73, 1.48, .73))
                link = LineString([anode, pad2])
                if (not accessible.covers(Point(feed)) or not BOARD_AREA.buffer(-.3).covers(footprint)
                        or footprint.intersects(body.union(fixed_obstacle))
                        or not BOARD_AREA.buffer(-.67).covers(link)
                        or link.buffer(.15).intersects(fixed_obstacle)
                        or Point(feed).buffer(.32).intersects(fixed_obstacle)
                        or link.distance(keep) < .155 or LineString([pad1, feed]).distance(keep) < .155
                        or link.distance(Point(cathode)) < .54):
                    continue
                score = min(1.1, Point(feed).distance(accessible.boundary))
                score -= .22 if inner else 0
                score -= .006*abs(relative) + .11*(spacing-2.30)
                yield Branch({**led, "angle": round(theta_angle(angle), 5)}, inner, anode,
                             cathode, resistor, theta, feed, body.union(footprint), score)


def theta_angle(angle):
    return (angle+180) % 360-180


def find_placements(path, interior, keep, fixed):
    fixed_obstacle = unary_union([
        Point(HOLE).buffer(3.51), CONNECTOR.buffer(.20),
        *(fixed_clearance(led) for led in fixed),
    ])
    rail_domain = BOARD_AREA.buffer(-.83).difference(keep.buffer(.325))
    outside_area = max(parts(rail_domain.difference(interior)), key=lambda p: p.area)
    inside_area = max(parts(rail_domain.intersection(interior)), key=lambda p: p.area)
    rail_areas = {False: outside_area, True: inside_area}
    winner = None
    best = float("-inf")
    phases = 72
    for index in range(phases):
        phase = path.length / 16 * (index+.5) / phases
        choices = []
        for led in sample_path(path, phase, interior):
            candidates = sorted(branch_candidate(led, interior, keep, fixed_obstacle, rail_areas),
                                key=lambda b: b.score, reverse=True)
            if not candidates:
                break
            match = next((c for c in candidates if all(not c.courtyard.intersects(other.courtyard)
                                                       for other in choices)), None)
            if match is None:
                break
            choices.append(match)
        if len(choices) == 16:
            score = sum(branch.score for branch in choices)
            if score > best:
                winner, best = choices, score
    if winner is None:
        raise RuntimeError("No equal-arclength phase has room for all 16 LED branches")
    return winner, rail_areas


def set_polygon(polyset, polygon):
    polyset.RemoveAllContours()
    polyset.NewOutline()
    for x, y in list(polygon.exterior.coords)[:-1]:
        p = vector((x, y))
        polyset.Append(p.x, p.y)
    for boundary in polygon.interiors:
        index = polyset.NewHole()
        for x, y in list(boundary.coords)[:-1]:
            p = vector((x, y))
            polyset.Append(p.x, p.y, 0, index)


def area(board, name, polygon, pour=True):
    z = pcb.ZONE(board)
    z.SetIsRuleArea(True)
    z.SetZoneName(name)
    layers = pcb.LSET()
    for layer in COPPER_LAYERS:
        layers.AddLayer(layer)
    z.SetLayerSet(layers)
    z.SetDoNotAllowTracks(True)
    z.SetDoNotAllowVias(True)
    z.SetDoNotAllowZoneFills(pour)
    z.SetDoNotAllowPads(False)
    z.SetDoNotAllowFootprints(False)
    set_polygon(z.Outline(), polygon)
    board.Add(z)


def add_silk(board, shapes):
    for shape in shapes:
        poly = pcb.SHAPE_POLY_SET()
        set_polygon(poly, shape)
        # KiCad graphics and their Gerber regions use linked holes.
        poly.Fracture()
        item = pcb.PCB_SHAPE(board)
        item.SetShape(pcb.SHAPE_T_POLY)
        item.SetPolyShape(poly)
        item.SetFilled(True)
        item.SetWidth(0)
        item.SetLayer(pcb.F_SilkS)
        board.Add(item)


def footprint(board, library, directory, name, ref):
    fp = pcb.FootprintLoad(str(directory), name)
    if fp is None:
        raise RuntimeError(f"Cannot load {library}:{name}")
    board.Add(fp)
    fp.SetFPIDAsString(f"{library}:{name}")
    fp.SetPath(pcb.KIID_PATH(f"/{uid(ref)}"))
    fp.SetReference(ref)
    fp.Flip(vector((0, 0)), False)
    fp.Value().SetVisible(False)
    return fp


def position(fp, at, angle):
    fp.SetOrientationDegrees(angle)
    fp.SetPosition(vector(at))
    return {pad.GetNumber(): pad for pad in fp.Pads() if pad.IsOnLayer(pcb.B_Mask)}


def configure_nets(board, fp, assignments):
    for pad in fp.Pads():
        pad.SetNet(board.FindNet(assignments[pad.GetNumber()]))


def layout_plan():
    rgba = reference()
    fixed = read_fixed_leds()
    path = contour_path(rgba)
    interior = Polygon(path)
    band = path.buffer(BAND_WIDTH/2, quad_segs=12)
    keep = unary_union([path.buffer(BAND_WIDTH/2+SETBACK, quad_segs=12),
                       Point(HOLE).buffer(HOLE_RADIUS, quad_segs=32),
                       *(Point(led["mm"]).buffer(FIXED_RADIUS+SETBACK, quad_segs=48)
                         for led in fixed)])
    branches, rail_areas = find_placements(path, interior, keep, fixed)
    return rgba, fixed, path, interior, band, keep, branches, rail_areas


def bridge_site(path, interior, band, keep, occupied, preferred_arc):
    for delta in (0, 1, -1, 2, -2, 3, -3, 4, -4, 5, -5, 6, -6, 7, -7):
        s = preferred_arc + delta
        at = point_at(path, s)
        p, q = (point_at(path, s+d) for d in (-1.25, 1.25))
        dx, dy = q[0]-p[0], q[1]-p[1]
        length = hypot(dx, dy)
        outside = (-dy/length, dx/length)
        if interior.covers(Point(shift(at, outside, 4.5))):
            outside = (-outside[0], -outside[1])
        tangent_angle = degrees(atan2(outside[1], -outside[0]))
        for angle in (round(tangent_angle/90)*90, tangent_angle):
            axis, _ = axes(angle)
            direction = (-axis[0], -axis[1])
            court = oriented_box(at, angle, (-3.83, -1.93, 3.83, 1.93))
            pads = [oriented_box(at, angle, (a, -1.675, b, 1.675))
                    for a, b in ((-3.575, -2.35), (2.35, 3.575))]
            fanouts = [LineString([shift(at, direction, side*3.39), shift(at, direction, side*4.53)])
                       for side in (1, -1)]
            if (court.intersects(occupied) or not BOARD_AREA.covers(court)
                    or any(pad.distance(band) < .18 for pad in pads)
                    or any(link.distance(keep) < .15 for link in fanouts)):
                continue
            return at, angle, court, fanouts
    raise RuntimeError(f"No jumper land on contour near {preferred_arc} mm")


def update_schematic(branches):
    source = SCHEMATIC.read_text(encoding="utf-8")
    first_pass = '(rev "B")' in source
    if first_pass:
        source = source.replace('(rev "B")', '(rev "C")', 1)
        source = source.replace("FR4-transmitted starlight and perimeter",
                                "Native silkscreen / FR4-transmitted contour and highlights")
        source = source.replace("PERIMETER LIGHTING", "CHARACTER CONTOUR LIGHTING")
        for x in (111.76, 137.16):
            for y in (55.88, 97.79):
                source = re.sub(rf"^  \(junction \(at {x} {y}\).*\n", "", source, flags=re.M)
            for y1, y2 in ((55.88, 59.69), (87.63, 97.79)):
                source = re.sub(rf"^  \(wire \(pts \(xy {x} {y1}\) \(xy {x} {y2}\)\).*\n",
                                "", source, flags=re.M)
        template = next(block for block in re.findall(r'^    \(symbol \(lib_id .*?^  \)', source,
                                                       re.M | re.S)
                        if '(property "Reference" "R1"' in block)
        additions = [
            note("CONTOUR POWER LINKS", 32, 114.3, 1.27, "bold"),
            *(label(net, x, y) for x in (111.76, 137.16)
              for y, net in ((59.69, "INNER_5V"), (87.63, "INNER_GND"))),
        ]
        for ref, y, outer, inner in (("R25", 130.81, "VBUS_5V", "INNER_5V"),
                                     ("R26", 153.67, "GND", "INNER_GND")):
            x = 38.1
            symbol = branch_symbol(template, "R1", ref, x, y, 0)
            additions.extend([
                symbol.replace('"510R"', '"0R"').replace("R_0603_1608Metric", "R_2512_6332Metric"),
                wire(x, y-8.89, x, y-3.81), label(outer, x, y-8.89),
                wire(x, y+3.81, x, y+8.89), label(inner, x, y+8.89),
            ])
        source = source.rstrip().removesuffix(")") + "  " + "\n  ".join(additions) + "\n)\n"
    for index, branch in enumerate(branches):
        x = round(68.58 + (index % 8)*24.13, 2)
        y = 123.19 if index < 8 else 146.05
        for line_y, names, target in ((y, ("/VBUS_5V", "/INNER_5V"), SUPPLY[branch.inner]),
                                      (y+19.05, ("/GND", "/INNER_GND"), GROUND[branch.inner])):
            pattern = rf'\(label "(?:{names[0][1:]}|{names[1][1:]})"( \(at {x:g} {line_y:g} 0\))'
            source, count = re.subn(pattern, lambda m: f'(label "{target[1:]}"{m[1]}', source)
            assert count == 1, (index, pattern)
    SCHEMATIC.write_text(source, encoding="utf-8")


def copper_zone(board, layer, net, polygon):
    zone = pcb.ZONE(board)
    zone.SetLayer(layer)
    zone.SetNet(net)
    zone.SetZoneName(net.GetNetname().removeprefix("/"))
    zone.SetPadConnection(pcb.ZONE_CONNECTION_FULL)
    zone.SetLocalClearance(pcb.FromMM(.25))
    zone.SetMinThickness(pcb.FromMM(.25))
    set_polygon(zone.Outline(), polygon)
    board.Add(zone)


def main():
    rgba, fixed, path, interior, band, keep, branches, _ = layout_plan()
    write_map(path, [branch.led for branch in branches])
    update_schematic(branches)
    board = pcb.LoadBoard(str(PCB_FILE))
    fps = {fp.GetReference(): fp for fp in board.GetFootprints()}
    for item in [*board.GetTracks(), *board.Zones()]:
        board.Delete(item)
    for item in board.GetDrawings():
        if item.GetLayer() == pcb.F_SilkS:
            board.Delete(item)
        elif isinstance(item, pcb.PCB_TEXT):
            msg = item.GetText().replace("REV B", "REV C")
            if "FRONT COLOR UV" in msg:
                msg = "NATIVE BLACK TOP SILK / WHITE MASK"
            item.SetText(msg)
    title = board.GetTitleBlock()
    title.SetRevision("C")
    board.SetTitleBlock(title)
    for net in (SUPPLY[True], GROUND[True]):
        if board.FindNet(net) is None:
            board.Add(pcb.NETINFO_ITEM(board, net))
    net = board.FindNet
    power_taps = defaultdict(list)
    front_obstacles = []

    def transition(name, at, inner=None):
        at = tuple(round(value, 6) for value in at)
        via(board, net(name), at)
        if inner is None:
            front_obstacles.append(Point(at).buffer(.30, quad_segs=24))
        else:
            power_taps[inner].append(at)

    area(board, "Character contour optical band, 3.0 mm", band)
    for index, polygon in enumerate(parts(path.buffer(BAND_WIDTH/2+SETBACK, quad_segs=12)), 1):
        area(board, f"Character contour track/via setback, 1.5 mm ({index})", polygon, pour=False)
    for item in fixed:
        opening = Point(item["mm"]).buffer(FIXED_RADIUS+SETBACK, quad_segs=48)
        area(board, f'{item["ref"]} optical setback', opening)
    add_silk(board, artwork_vectors(rgba, fixed))

    for branch in branches:
        ref, rref = branch.led["ref"], branch.led["resistor"]
        board.Delete(fps[ref])
        d = footprint(board, "Kasumi", ROOT / "Kasumi.pretty", EDGE_FOOTPRINT, ref)
        d.SetValue("610-615 nm")
        d.SetField("Description", "Light emitting diode")
        at, angle = (branch.led["x"], branch.led["y"]), branch.led["angle"]
        position(d, at, angle)
        d.Reference().SetPosition(vector(shift(at, axes(angle)[1], -1.63)))
        gnd, supply = GROUND[branch.inner], SUPPLY[branch.inner]
        anode = f"Net-({ref}-A)"
        configure_nets(board, d, {"1": gnd, "2": anode})
        r = fps[rref]
        pads = position(r, branch.resistor_at, branch.resistor_angle)
        if rref == "R24" and xy(r.Reference())[0] < 1.75:
            r.Reference().SetPosition(vector((2.24, 11.7)))
            r.Reference().SetTextAngleDegrees(0)
        configure_nets(board, r, {"1": supply, "2": anode})
        route(board, net(anode), [branch.anode_end, xy(pads["2"])])
        route(board, net(supply), [xy(pads["1"]), branch.feed_at])
        transition(supply, branch.feed_at, branch.inner)
        transition(gnd, branch.cathode_via)

    for index, item in enumerate(fixed, 1):
        d = fps[item["ref"]]
        assert xy(d) == tuple(item["mm"])
        at, angle, axis = fixed_branch(item)
        position(d, at, angle)
        inner = index <= 2
        gnd, supply, anode = GROUND[inner], SUPPLY[inner], f'Net-({item["ref"]}-A)'
        configure_nets(board, d, {"1": gnd, "2": anode})
        r = fps[f"R{index}"]
        resistor = shift(at, axis, 5.25)
        pads = position(r, resistor, angle+180)
        configure_nets(board, r, {"1": supply, "2": anode})
        route(board, net(anode), [shift(at, axis, 3.07), xy(pads["2"])])
        if index != 1:
            cathode = shift(at, axis, -3.65)
            route(board, net(gnd), [shift(at, axis, -3.07), cathode], .28)
            transition(gnd, cathode)
        feed_at = shift(resistor, axis, 1.80)
        route(board, net(supply), [xy(pads["1"]), feed_at])
        transition(supply, feed_at, inner)

    connector = {pad.GetNumber(): pad for pad in fps["J1"].Pads() if pad.GetNumber() != "SH"}
    for pin in ("A9", "B9"):
        x, y = xy(connector[pin])
        feed = (x, 88.26)
        route(board, net(SUPPLY[False]), [(x, y), feed], POWER_WIDTH)
        transition(SUPPLY[False], feed, False)
    for pin, side in (("A12", -1), ("B12", 1)):
        x, y = xy(connector[pin])
        ground_via = (x, 88.22)
        shield_x = 35+side*5.125
        route(board, net(GROUND[False]), [(x, y), ground_via, (shield_x-side*.58, 88.22),
                                         (shield_x, 88.8), (shield_x, 89.1225)], POWER_WIDTH)
        transition(GROUND[False], ground_via)
        transition(GROUND[False], (shield_x, 88.8))
    for pin, ref, out_x in (("B5", "R8", 26.9), ("A5", "R7", 43.1)):
        pad = position(fps[ref], (out_x, 89.18), -90)["1"]
        x, y = xy(connector[pin])
        cc = connector[pin].GetNetname()
        first = (x, 88.16)
        last = (out_x, 87.42)
        front = [first, (x, 87.78), (x+(.36 if out_x > x else -.36), 87.42), last]
        route(board, net(cc), [(x, y), first], .23)
        route(board, net(cc), front, .23, pcb.F_Cu)
        front_obstacles.append(LineString(front).buffer(.115))
        route(board, net(cc), [last, xy(pad)], .23)
        transition(cc, first)
        transition(cc, last)

    occupied = unary_union([b.courtyard for b in branches])
    for ref, target, mapping in (("R25", 59.7, SUPPLY), ("R26", 91.8, GROUND)):
        at, angle, court, fanouts = bridge_site(path, interior, band, keep, occupied, target)
        occupied = occupied.union(court)
        if ref in fps:
            board.Delete(fps[ref])
        r = footprint(board, "Resistor_SMD", RESISTORS, "R_2512_6332Metric", ref)
        r.SetValue("0R")
        r.SetField("Description", "Resistor")
        position(r, at, angle)
        configure_nets(board, r, {"1": mapping[False], "2": mapping[True]})
        for inner, run in zip((False, True), fanouts):
            points = list(run.coords)
            route(board, net(mapping[inner]), points, .28)
            transition(mapping[inner], points[-1], inner if mapping == SUPPLY else None)

    obstacles = unary_union(front_obstacles).buffer(POWER_WIDTH/2 + .225)
    front = BOARD_AREA.buffer(-.83).difference(keep.buffer(.322).union(obstacles))
    for inner, taps in power_taps.items():
        rail_area = front.intersection(interior) if inner else front.difference(interior)
        for run in rail_paths(rail_area, taps, BOARD):
            route(board, net(SUPPLY[inner]), run, POWER_WIDTH, pcb.F_Cu)

    for layer in COPPER_LAYERS:
        for inner in (False, True):
            polygon = interior if inner else box(0, 0, *BOARD).difference(interior)
            copper_zone(board, layer, net(GROUND[inner]), polygon)

    board.BuildConnectivity()
    pcb.ZONE_FILLER(board).Fill(board.Zones())
    pcb.SaveBoard(str(PCB_FILE), board)
    source = PCB_FILE.read_text(encoding="utf-8")
    source = re.sub(r'(\(type "(?:Top|Bottom) Silk Screen"\))(?:\s*\(color "[^"]+"\))?',
                    r'\1\n\t\t\t\t(color "Black")', source)
    PCB_FILE.write_text(source, encoding="utf-8")


if __name__ == "__main__":
    main()
