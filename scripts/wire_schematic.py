"""Add the connected rails and annotations to the MCP-created schematic."""

from pathlib import Path
from uuid import uuid4

SCHEMATIC = Path(__file__).resolve().parents[1] / "Kasumi_LightPCB.kicad_sch"
elements = []


def wire(a, b):
    elements.append(f'(wire (pts (xy {a[0]:g} {a[1]:g}) (xy {b[0]:g} {b[1]:g}))'
                    f' (stroke (width 0) (type default)) (uuid "{uuid4()}"))')


def junction(x, y):
    elements.append(f'(junction (at {x:g} {y:g}) (diameter 0) (color 0 0 0 0)'
                    f' (uuid "{uuid4()}"))')


def rail(y, xs):
    for a, b in zip(xs, xs[1:]):
        wire((a, y), (b, y))
    for x in xs[1:-1]:
        junction(x, y)


def label(name, x, y):
    elements.append(f'(label "{name}" (at {x:g} {y:g} 0)'
                    f' (effects (font (size 1.27 1.27)) (justify left bottom)) (uuid "{uuid4()}"))')


def note(body, x, y, size=1.27, bold=""):
    elements.append(f'(text "{body}" (at {x:g} {y:g} 0) (effects'
                    f' (font (size {size:g} {size:g}) {bold}) (justify left)) (uuid "{uuid4()}"))')


def main():
    source = SCHEMATIC.read_text(encoding="utf-8")
    if '(label "VBUS_5V"' in source:
        raise SystemExit("The schematic already contains the connected rails.")
    branches = [round(111.76 + 25.4*i, 2) for i in range(6)]
    rail(55.88, [60.96, 76.2, *branches])
    rail(97.79, [38.1, 45.72, 68.58, 76.2, 81.28, *branches])
    wire((76.2, 50.8), (76.2, 55.88))
    wire((76.2, 91.44), (76.2, 97.79))
    label("VBUS_5V", 76.2, 55.88)
    label("GND", 81.28, 97.79)
    for x in (38.1, 45.72):
        wire((x, 81.28), (x, 97.79))
    for x, y, net in [(68.58, 68.58, "CC1"), (81.28, 71.12, "CC2")]:
        wire((60.96, y), (64.77, y))
        label(net, 64.77, y)
        wire((x, 74.93), (x, 77.47))
        label(net, x, 74.93)
        wire((x, 85.09), (x, 97.79))

    for i, x in enumerate(branches, 1):
        wire((x, 55.88), (x, 59.69))
        wire((x, 67.31), (x, 80.01))
        wire((x, 87.63), (x, 97.79))
        mote = "Eye / L" if i == 1 else "Eye / R" if i == 2 else f"Star {i-2}"
        note(mote, x-3.81, 104.14, 1.016)

    note("USB TYPE-C  /  5 V INPUT", 35.56, 38.1, 2.032, "bold")
    note("PARALLEL STARLIGHT BRANCHES", 109.22, 38.1, 2.032, "bold")
    note("390R per LED: (5.0 V - 2.0 V) / 390R = 7.7 mA, nominal total 46 mA.", 109.22, 44.45)
    note("All LEDs and USB-C mount on the back. Front mask stays white for diffusion.", 39.37, 134.62)
    note("Optical path: no copper at the center, exposed rear FR4, intact 0.8 mm laminate.", 39.37, 139.7)
    note("LED: use 0603 reverse-mount 610-615 nm sorted parts. See assembly notes.", 39.37, 144.78)
    title = ('\n  (title_block (title "Kasumi Light PCB") (rev "A") (date "2026-12-08")'
             ' (comment 1 "USB-C powered / FR4-transmitted starlight"))')
    source = source.replace('(paper "A4")', '(paper "A4")' + title, 1)
    source = source.rstrip().removesuffix(")") + "  " + "\n  ".join(elements) + "\n)\n"
    SCHEMATIC.write_text(source, encoding="utf-8")


if __name__ == "__main__":
    main()
