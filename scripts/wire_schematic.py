"""Extend the Rev A schematic with sixteen Rev B edge-light branches."""

from pathlib import Path
import re
from uuid import UUID, uuid5

SCHEMATIC = Path(__file__).resolve().parents[1] / "Kasumi_LightPCB.kicad_sch"
NAMESPACE = UUID("25f8f5b1-9c34-42b7-a4e2-ed4a71289899")
EDGE_FOOTPRINT = "LED_0603_Reverse_FR4_Edge"


def uid(name):
    return str(uuid5(NAMESPACE, f"Rev B {name}"))


def wire(x1, y1, x2, y2):
    return (f'(wire (pts (xy {x1:g} {y1:g}) (xy {x2:g} {y2:g}))'
            f' (stroke (width 0) (type default)) (uuid "{uid((x1, y1, x2, y2))}"))')


def label(name, x, y):
    return (f'(label "{name}" (at {x:g} {y:g} 0)'
            f' (effects (font (size 1.27 1.27)) (justify left bottom))'
            f' (uuid "{uid((name, x, y))}"))')


def note(body, x, y, size=1.27, weight=""):
    return (f'(text "{body}" (at {x:g} {y:g} 0) (effects'
            f' (font (size {size:g} {size:g}) {weight}) (justify left))'
            f' (uuid "{uid(body)}"))')


def branch_symbol(template, old_ref, ref, x, y, angle):
    src_x, src_y = map(float, re.search(r'\(at ([\d.]+) ([\d.]+)', template).groups())
    symbol = re.sub(
        r'\(at ([\d.]+) ([\d.]+) ([\d.]+)\)',
        lambda m: f'(at {float(m[1])-src_x+x:g} {float(m[2])-src_y+y:g} {m[3]})',
        template,
    )
    symbol = symbol.replace(f'"{old_ref}"', f'"{ref}"')
    symbol = symbol.replace('"390R"', '"510R"')
    symbol = symbol.replace('Kasumi:LED_0603_Reverse_FR4"', f'Kasumi:{EDGE_FOOTPRINT}"')
    # The two branches share the library symbol, never placed-instance UUIDs.
    identifiers = iter((uid(ref), uid(f"{ref} pin 1"), uid(f"{ref} pin 2")))
    symbol = re.sub(r'\(uuid "[0-9a-f-]+"\)', lambda m: f'(uuid "{next(identifiers)}")', symbol)
    assert f'(at {x:g} {y:g} {angle})' in symbol
    return symbol.expandtabs(2)


def main():
    source = SCHEMATIC.read_text(encoding="utf-8")
    if '(rev "A")' not in source:
        return
    resistor, diode = [
        next(block for block in re.findall(r'^    \(symbol \(lib_id .*?^  \)', source, re.M | re.S)
             if f'(property "Reference" "{ref}"' in block)
        for ref in ("R1", "D1")
    ]
    source = source.replace('(rev "A")', '(rev "B")', 1)
    source = source.replace('USB-C powered / FR4-transmitted starlight',
                            'USB-C powered / FR4-transmitted starlight and perimeter')
    source = source.replace('nominal total 46 mA.', 'six eye / star LEDs.')
    source = re.sub(r'^  \(text "(?:All LEDs and USB-C|Optical path:|LED: use).*\n',
                    '', source, flags=re.M)
    additions = [
        note("PERIMETER LIGHTING", 68.58, 114.3, 2.032, "bold"),
        note("16 branches at 510R / 5.9 mA each. All 22 LEDs draw about 140 mA at 5 V.",
             68.58, 119.38),
    ]
    for i in range(16):
        x = round(68.58 + (i % 8) * 24.13, 2)
        top = 123.19 if i < 8 else 146.05
        r, d = top+5.08, top+13.97
        bottom = top+19.05
        additions.extend([
            branch_symbol(resistor, "R1", f"R{i+9}", x, r, 0),
            branch_symbol(diode, "D1", f"D{i+7}", x, d, 90),
            wire(x, top, x, r-3.81),
            wire(x, r+3.81, x, d-3.81),
            wire(x, d+3.81, x, bottom),
            label("VBUS_5V", x, top),
            label("GND", x, bottom),
        ])
    source = source.rstrip().removesuffix(")") + "  " + "\n  ".join(additions) + "\n)\n"
    SCHEMATIC.write_text(source, encoding="utf-8")


if __name__ == "__main__":
    main()
