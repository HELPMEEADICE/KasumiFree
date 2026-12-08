"""Place and route the Rev B optical footprints with KiCad's pcbnew module."""

from collections import defaultdict
from math import cos, pi, sin
from pathlib import Path

import pcbnew as pcb

from map_art import BOARD, CORNER, RING_CENTER, RING_WIDTH, TRACK_SETBACK, USB_GAP, points
from wire_schematic import EDGE_FOOTPRINT, uid

ROOT = Path(__file__).resolve().parents[1]
PCB_FILE = ROOT / "Kasumi_LightPCB.kicad_pcb"
COPPER_LAYERS = (pcb.F_Cu, pcb.B_Cu)
RIM_OUTER = RING_CENTER - RING_WIDTH / 2
RIM_INNER = RING_CENTER + RING_WIDTH / 2
POWER_WIDTH = 0.60
WINDOW_RADIUS = 1.4


def vector(point):
    return pcb.VECTOR2I(*(pcb.FromMM(n) for n in point))


def xy(item):
    point = item.GetPosition()
    return pcb.ToMM(point.x), pcb.ToMM(point.y)


def shift(point, direction, distance):
    return tuple(round(v+d*distance, 5) for v, d in zip(point, direction))


def route(board, net, path, width=0.28, layer=pcb.B_Cu):
    for start, end in zip(path, path[1:]):
        if start == end:
            continue
        track = pcb.PCB_TRACK(board)
        track.SetStart(vector(start))
        track.SetEnd(vector(end))
        track.SetWidth(pcb.FromMM(width))
        track.SetLayer(layer)
        track.SetNet(net)
        board.Add(track)


def via(board, net, point):
    item = pcb.PCB_VIA(board)
    item.SetViaType(pcb.VIATYPE_THROUGH)
    item.SetLayerPair(*COPPER_LAYERS)
    item.SetPosition(vector(point))
    item.SetWidth(pcb.FromMM(0.6))
    item.SetDrill(pcb.FromMM(0.3))
    item.SetNet(net)
    board.Add(item)


def outline(zone, points):
    contour = zone.Outline()
    contour.RemoveAllContours()
    contour.NewOutline()
    for point in points:
        v = vector(point)
        contour.Append(v.x, v.y)


def keepout(board, name, polygon, copper_pours):
    rule = pcb.ZONE(board)
    rule.SetIsRuleArea(True)
    rule.SetZoneName(name)
    layers = pcb.LSET()
    for layer in COPPER_LAYERS:
        layers.AddLayer(layer)
    rule.SetLayerSet(layers)
    rule.SetDoNotAllowTracks(True)
    rule.SetDoNotAllowVias(True)
    rule.SetDoNotAllowZoneFills(copper_pours)
    rule.SetDoNotAllowPads(False)
    rule.SetDoNotAllowFootprints(False)
    outline(rule, polygon)
    board.Add(rule)


def rim_profile(inset):
    """Follow an offset board outline, starting just left of the USB-C gap."""
    w, h = BOARD
    left, right = USB_GAP
    r = CORNER - inset
    if r <= 0:
        return [(left, h-inset), (inset, h-inset), (inset, inset),
                (w-inset, inset), (w-inset, h-inset), (right, h-inset)]
    path = [(left, h-inset)]
    corners = [(CORNER, h-CORNER, 90), (CORNER, CORNER, 180),
               (w-CORNER, CORNER, 270), (w-CORNER, h-CORNER, 360)]
    for x, y, angle in corners:
        for step in range(17):
            a = (angle+step*90/16) * pi/180
            path.append((x+r*cos(a), y+r*sin(a)))
    return [*path, (right, h-inset)]


def place(board, footprints, ref, library, path, name, value, description):
    fp = footprints.get(ref)
    if fp is None:
        fp = pcb.FootprintLoad(str(path), name)
        if fp is None:
            raise RuntimeError(f"Missing footprint {library}:{name} in {path}")
        board.Add(fp)
        fp.SetFPIDAsString(f"{library}:{name}")
        fp.SetPath(pcb.KIID_PATH(f"/{uid(ref)}"))
        fp.SetReference(ref)
        fp.Flip(vector((0, 0)), False)
        footprints[ref] = fp
    fp.SetValue(value)
    fp.SetField("Description", description)
    fp.Value().SetVisible(False)
    return fp


def positions(fp, at, orientation):
    fp.SetOrientationDegrees(orientation)
    fp.SetPosition(vector(at))
    # Some footprints have a second, masked copper land for each solder pad.
    return {pad.GetNumber(): pad for pad in fp.Pads() if pad.IsOnLayer(pcb.B_Mask)}


def main():
    board = pcb.LoadBoard(str(PCB_FILE))
    if board.GetTitleBlock().GetRevision() == "C":
        raise SystemExit("Generate the Rev C layout with scripts/rev_c_layout.py.")
    footprints = {fp.GetReference(): fp for fp in board.GetFootprints()}
    supply = board.FindNet("/VBUS_5V")
    ground = board.FindNet("/GND")
    resistors = Path(pcb.__file__).resolve().parents[2] / "footprints/Resistor_SMD.pretty"
    if not resistors.is_dir():
        # Windows installs pcbnew under lib/pythonX/site-packages.
        resistors = next(parent / "share/kicad/footprints/Resistor_SMD.pretty"
                         for parent in Path(pcb.__file__).resolve().parents
                         if (parent / "share/kicad/footprints/Resistor_SMD.pretty").is_dir())

    for track in list(board.GetTracks()):
        board.Delete(track)
    for zone in list(board.Zones()):
        if zone.GetIsRuleArea():
            if zone.GetZoneName().startswith("Perimeter"):
                board.Delete(zone)
        else:
            # Keep both planes on the inner side, with a tongue under the USB-C shell.
            w, h = BOARD
            a, b = USB_GAP
            inset = RIM_INNER + .02
            outline(zone, [(inset, inset), (w-inset, inset), (w-inset, h-inset),
                           (b-.02, h-inset), (b-.02, h), (a+.02, h),
                           (a+.02, h-inset), (inset, h-inset)])

    keepout(board, "Perimeter optical band (3.0 mm)",
            rim_profile(RIM_OUTER) + rim_profile(RIM_INNER)[::-1], copper_pours=True)
    keepout(board, "Perimeter track setback (1.5 mm)",
            rim_profile(RIM_INNER) + rim_profile(RIM_INNER+TRACK_SETBACK)[::-1],
            copper_pours=False)

    # The front VBUS rail has four sides and branches to short top-layer fanouts.
    rail_left, rail_right, rail_top, rail_bottom = 16.35, 56.5, 10.7, 81.0
    taps = defaultdict(list)

    def feed(at, side):
        x, y = at
        if side in ("top", "bottom"):
            tap = (min(rail_right, max(rail_left, x)), rail_top if side == "top" else rail_bottom)
        else:
            tap = (rail_left if side == "left" else rail_right, y)
        route(board, supply, [at, tap], POWER_WIDTH, pcb.F_Cu)
        taps[side].append(tap)

    for n, led in enumerate(points()[:6], 1):
        x, y = led["mm"]
        assert xy(footprints[led["ref"]]) == (x, y)
        resistor = footprints[f"R{n}"]
        # Keep the upper-right star's resistor clear of the nearest rim branch.
        resistor_at = (56.25, 25.90) if n == 4 else (x, y+5.15)
        bend = [(56.25, y+6.83)] if n == 4 else []
        r = positions(resistor, resistor_at, 90)
        route(board, r["2"].GetNet(), [(x, y+3.08), *bend, xy(r["2"])])
        route(board, ground, [(x, y-3.08), (x, y-3.65)])
        feed_at = (resistor_at[0], resistor_at[1]+1.8)
        route(board, supply, [xy(r["1"]), feed_at])
        via(board, supply, feed_at)
        feed(feed_at, "left" if n in (1, 3, 5) else "right")

    sides = {
        "top": ((0, 1), 0, 90),
        "right": ((-1, 0), -90, 0),
        "bottom": ((0, -1), 180, -90),
        "left": ((1, 0), 90, 180),
    }
    for led in points()[6:]:
        d_ref, r_ref = led["ref"], led["resistor"]
        side = led["target"].removeprefix("edge_")
        direction, d_angle, r_angle = sides[side]
        d = place(board, footprints, d_ref, "Kasumi", ROOT / "Kasumi.pretty",
                  EDGE_FOOTPRINT, "610-615 nm", "Light emitting diode")
        end = positions(d, led["mm"], d_angle)
        name = f"Net-({d_ref}-A)"
        anode = board.FindNet(name)
        if anode is None:
            anode = pcb.NETINFO_ITEM(board, name)
            board.Add(anode)
        for pad in d.Pads():
            pad.SetNet(ground if pad.GetNumber() == "1" else anode)
        a = xy(end["2"])
        assert xy(end["1"]) != a
        r = place(board, footprints, r_ref, "Resistor_SMD", resistors, "R_0603_1608Metric",
                  "510R", "Resistor")
        pads = positions(r, shift(a, direction, 5.7), r_angle)
        pads["1"].SetNet(supply)
        pads["2"].SetNet(anode)
        route(board, anode, [shift(a, direction, 3.38), xy(pads["2"])])
        feed_at = shift(a, direction, 7.45)
        route(board, supply, [xy(pads["1"]), feed_at])
        via(board, supply, feed_at)
        feed(feed_at, side)
        # Put the references on the outer side of the package and away from the terminations.
        d.Reference().SetPosition(vector(shift(led["mm"], direction, -1.55)))
        r.Reference().SetPosition(vector(shift(xy(r), (-direction[1], direction[0]), 1.55)))

    connector = {pad.GetNumber(): pad for pad in footprints["J1"].Pads()
                 if pad.GetNumber() != "SH"}
    for pin in ("A9", "B9"):
        x, y = xy(connector[pin])
        feed_at = (x, 87.4)
        route(board, supply, [(x, y), feed_at], POWER_WIDTH)
        via(board, supply, feed_at)
        feed(feed_at, "bottom")
    for pin, sign in (("A12", -1), ("B12", 1)):
        x, y = xy(connector[pin])
        pin_via = (x+sign*.6, 86.75)
        shield_x = 35+sign*5.125
        route(board, ground, [(x, y), (x, 87.35), pin_via,
                              (shield_x-sign*.25, 86.75), (shield_x, 87),
                              (shield_x, 89.1225)], POWER_WIDTH)
        via(board, ground, pin_via)
        via(board, ground, (shield_x, 87))
    for pin, ref, bend in (("B5", "R8", 32.7), ("A5", "R7", 37.3)):
        r = next(pad for pad in footprints[ref].Pads() if pad.GetNumber() == "1")
        x, y = xy(connector[pin])
        route(board, r.GetNet(), [(x, y), (x, 86.25), (bend, 84.45), xy(r)], .23)

    nw, ne = (rail_left, rail_top), (rail_right, rail_top)
    sw, se = (rail_left, rail_bottom), (rail_right, rail_bottom)
    for side, corners, axis in (("top", (nw, ne), 0), ("bottom", (sw, se), 0),
                                ("left", (nw, sw), 1), ("right", (ne, se), 1)):
        path = sorted(set((*corners, *taps[side])), key=lambda pt: pt[axis])
        route(board, supply, path, POWER_WIDTH, pcb.F_Cu)
    for point in ((18, 12.5), (53.5, 12.5), (18, 80), (53.5, 80),
                  (10.5, 53), (59, 52), (35, 8.5), (35, 84)):
        via(board, ground, point)

    title = board.GetTitleBlock()
    title.SetRevision("B")
    board.SetTitleBlock(title)
    for item in board.GetDrawings():
        if not isinstance(item, pcb.PCB_TEXT):
            continue
        message = item.GetText().replace("REV A", "REV B")
        item.SetText(message.replace("front_uv_70x95mm.png", "front_uv_70x95mm_revB.png"))
    board.BuildConnectivity()
    pcb.ZONE_FILLER(board).Fill(board.Zones())
    pcb.SaveBoard(str(PCB_FILE), board)


if __name__ == "__main__":
    main()
