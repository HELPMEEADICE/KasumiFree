"""Complete the MCP-placed board using KiCad's bundled pcbnew Python module."""

import json
from math import cos, pi, sin
from pathlib import Path

import pcbnew as pcb

ROOT = Path(__file__).resolve().parents[1]
BOARD = ROOT / "Kasumi_LightPCB.kicad_pcb"
WINDOW_RADIUS = 1.4
TRACK_SETBACK = 1.5
KEEPOUT_RADIUS = WINDOW_RADIUS + TRACK_SETBACK


def vector(point):
    return pcb.VECTOR2I(*(pcb.FromMM(x) for x in point))


def xy(item):
    point = item.GetPosition()
    return pcb.ToMM(point.x), pcb.ToMM(point.y)


def route(board, net, points, width=0.28, layer=pcb.B_Cu):
    for a, b in zip(points, points[1:]):
        if a == b:
            continue
        track = pcb.PCB_TRACK(board)
        track.SetStart(vector(a))
        track.SetEnd(vector(b))
        track.SetWidth(pcb.FromMM(width))
        track.SetLayer(layer)
        track.SetNet(net)
        board.Add(track)


def via(board, net, point):
    item = pcb.PCB_VIA(board)
    item.SetViaType(pcb.VIATYPE_THROUGH)
    item.SetLayerPair(pcb.F_Cu, pcb.B_Cu)
    item.SetPosition(vector(point))
    item.SetWidth(pcb.FromMM(0.6))
    item.SetDrill(pcb.FromMM(0.3))
    item.SetNet(net)
    board.Add(item)


def keepout(board, ref, x, y):
    rule = pcb.ZONE(board)
    rule.SetIsRuleArea(True)
    rule.SetZoneName(f"{ref} Optical setback")
    layers = pcb.LSET()
    layers.AddLayer(pcb.F_Cu)
    layers.AddLayer(pcb.B_Cu)
    rule.SetLayerSet(layers)
    rule.SetDoNotAllowTracks(True)
    rule.SetDoNotAllowVias(True)
    rule.SetDoNotAllowZoneFills(True)
    rule.SetDoNotAllowPads(False)
    rule.SetDoNotAllowFootprints(False)
    outline = rule.Outline()
    outline.NewOutline()
    for i in range(96):
        angle = i * 2*pi / 96
        point = vector((x + KEEPOUT_RADIUS*cos(angle), y + KEEPOUT_RADIUS*sin(angle)))
        outline.Append(point.x, point.y)
    board.Add(rule)


def text(board, message, at, size, layer=pcb.B_SilkS):
    item = pcb.PCB_TEXT(board)
    item.SetText(message)
    item.SetLayer(layer)
    item.SetPosition(vector(at))
    item.SetTextSize(vector((size, size)))
    item.SetTextThickness(pcb.FromMM(max(0.12, size/7)))
    item.SetMirrored(layer == pcb.B_SilkS)
    board.Add(item)


def finish_stackup():
    source = BOARD.read_text(encoding="utf-8")
    if "\t\t(stackup\n" in source:
        return
    stackup = """		(stackup
			(layer "F.SilkS" (type "Top Silk Screen"))
			(layer "F.Paste" (type "Top Solder Paste"))
			(layer "F.Mask" (type "Top Solder Mask") (color "White") (thickness 0.01))
			(layer "F.Cu" (type "copper") (thickness 0.035))
			(layer "dielectric 1" (type "core") (thickness 0.71) (material "FR4")
				(epsilon_r 4.5) (loss_tangent 0.02))
			(layer "B.Cu" (type "copper") (thickness 0.035))
			(layer "B.Mask" (type "Bottom Solder Mask") (color "White") (thickness 0.01))
			(layer "B.Paste" (type "Bottom Solder Paste"))
			(layer "B.SilkS" (type "Bottom Silk Screen"))
			(copper_finish "ENIG")
			(dielectric_constraints no)
		)
"""
    BOARD.write_text(source.replace("\t(setup\n", "\t(setup\n" + stackup, 1), encoding="utf-8")


def main():
    board = pcb.LoadBoard(str(BOARD))
    if list(board.GetTracks()):
        raise SystemExit("Board already has routing. Use the unrouted MCP board.")
    design = board.GetDesignSettings()
    design.SetBoardThickness(pcb.FromMM(0.8))
    # 0.15 mm mask web at each LED, including the independent mask-only aperture.
    design.m_SolderMaskMinWidth = pcb.FromMM(0.13)
    board.GetTitleBlock().SetRevision("A")
    footprints = {fp.GetReference(): fp for fp in board.GetFootprints()}
    pads = {
        ref: {pad.GetNumber(): pad for pad in fp.Pads()}
        for ref, fp in footprints.items()
    }
    for fp in footprints.values():
        fp.Value().SetVisible(False)
    footprints["H1"].Reference().SetVisible(False)
    footprints["J1"].SetPosition(vector((35, 92.1)))

    data = json.loads((ROOT / "led_coords.json").read_text(encoding="utf-8"))
    for led in data["leds"]:
        ref = led["ref"]
        x, y = led["mm"]
        assert xy(footprints[ref]) == (x, y)
        keepout(board, ref, x, y)

    stage = {1: [(28.006, 75), (25, 78.006)],
             2: [(32.018, 53), (44.5, 65.482)],
             4: [(60, 26), (53, 33)]}
    for n in range(1, 7):
        led = footprints[f"D{n}"]
        x, y = xy(led)
        end = pads[f"R{n}"]["2"]
        route(board, end.GetNet(), [(x, round(y+3.08, 3)), *stage.get(n, []), xy(end)])
        # Bring the ground onto the rear plane immediately outside the blackout.
        # The own-footprint copper tails span the setback under intact mask.
        gnd = pads[f"D{n}"]["1"].GetNet()
        route(board, gnd, [(x, round(y-3.08, 3)), (x, round(y-3.55, 3))])

    vbus = pads["J1"]["A9"].GetNet()
    for refs in ((3, 5, 1), (2, 4, 6)):
        rail_x = sorted(xy(pads[f"R{n}"]["1"])[0] for n in refs)
        left = refs[0] == 3
        bus_end = 27 if left else 43
        rail_x.append(bus_end)
        rail_x.sort()
        route(board, vbus, [(x, 91.75) for x in rail_x], width=0.45)
        via(board, vbus, (bus_end, 91.75))
        for n in refs:
            start = xy(pads[f"R{n}"]["1"])
            route(board, vbus, [start, (start[0], 91.75)], width=0.36)

    for pin, x in (("A9", 33.48), ("B9", 36.52)):
        route(board, vbus, [xy(pads["J1"][pin]), (x, 87.4)], width=0.36)
        via(board, vbus, (x, 87.4))
    route(board, vbus, [(27, 91.75), (27, 89.75), (29.35, 87.4), (33.48, 87.4),
                       (36.52, 87.4), (40.65, 87.4), (43, 89.75), (43, 91.75)],
          width=0.45, layer=pcb.F_Cu)
    gnd = pads["J1"]["A12"].GetNet()
    for point in ((28.4, 89.7), (41.6, 89.7)):
        via(board, gnd, point)

    for pin, res, x, bend in (("B5", "R8", 34.5, 32.7), ("A5", "R7", 35.5, 37.3)):
        start = pads["J1"][pin]
        route(board, start.GetNet(),
              [xy(start), (x, 86.25), (bend, 84.45), xy(pads[res]["1"])], width=0.23)

    text(board, "KASUMI  /  STARLIGHT", (35, 49), 1.85)
    text(board, "5 V USB-C   /   REV A", (35, 52.8), 1.04)
    text(board, "WHITE MASK / 0.8 mm FR4 / KEEP LAMINATE IN OPTICAL WINDOWS",
         (35, 46), 1.12, pcb.Cmts_User)
    text(board, "FRONT COLOR UV ARTWORK: front_uv_70x95mm.png",
         (35, 50), 1.12, pcb.Cmts_User)
    board.BuildConnectivity()
    pcb.ZONE_FILLER(board).Fill(board.Zones())
    pcb.SaveBoard(str(BOARD), board)
    finish_stackup()


if __name__ == "__main__":
    main()
