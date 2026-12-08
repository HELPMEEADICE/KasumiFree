"""Convert the numbered reference to native monochrome artwork and a contour map."""

import json
from math import atan2, degrees, hypot
from pathlib import Path

import cv2
import numpy as np
from shapely.geometry import LineString, Point, Polygon, box


ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "assets"
COORDS = ROOT / "contour_leds_revC.json"
BOARD = (70, 95)
SCALE = 0.071
ORIGIN = (-6.038, -4.008)
HOLE = (35, 4)
HOLE_RADIUS = 1.6
OFFSET = 3.0
BAND_WIDTH = 3.0
SETBACK = 1.5
SILK_CLEAR = 0.75
PPMM = 64
LED_COUNT = 16


def parts(geometry):
    if geometry.is_empty:
        return
    if geometry.geom_type == "Polygon":
        yield geometry
    elif hasattr(geometry, "geoms"):
        for part in geometry.geoms:
            yield from parts(part)


def reference():
    rgba = cv2.imread(str(ASSETS / "kasumi_ref.png"), cv2.IMREAD_UNCHANGED)
    if rgba is None or rgba.shape != (1400, 1100, 4):
        raise ValueError("Expected the 1100 × 1400 transparent reference no. 5")
    return rgba


def source_to_board(pixel):
    return tuple(round(origin + value * SCALE, 3) for origin, value in zip(ORIGIN, pixel))


def contour_path(rgba):
    alpha = (rgba[:, :, 3] >= 128).astype(np.uint8)
    contours, _ = cv2.findContours(alpha, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    largest = max(contours, key=cv2.contourArea)
    silhouette = Polygon(largest[:, 0, :] * SCALE + ORIGIN).buffer(0)
    offset = silhouette.buffer(OFFSET, quad_segs=16)
    # Smooth narrow notches, then round the transitions into the hardware cutaways.
    offset = offset.buffer(1.65, quad_segs=12).buffer(-1.65, quad_segs=12)
    hole_margin = Point(HOLE).buffer(4.46, quad_segs=32)
    usb_margin = box(26.0, 84.0, 44.0, 96.0)
    fitted = offset.difference(hole_margin.union(usb_margin))
    smooth = fitted.buffer(-0.70, quad_segs=12).buffer(0.70, quad_segs=12)
    main = max(parts(smooth), key=lambda p: p.area)
    return LineString(main.exterior.coords).simplify(0.035)


def sample_path(path, phase, interior):
    """Sample by arclength. KiCad's positive rotation is CCW in the front view."""
    pitch = path.length / LED_COUNT
    samples = []
    for index in range(LED_COUNT):
        s = (phase + index*pitch) % path.length
        pt = path.interpolate(s)
        a = path.interpolate((s-0.60) % path.length)
        b = path.interpolate((s+0.60) % path.length)
        tangent = (b.x-a.x, b.y-a.y)
        angle = degrees(atan2(-tangent[1], tangent[0]))
        # Outward-facing covered lands are the default. Reversing a footprint
        # changes polarity around the tangent, not the tangent axis.
        normal = (tangent[1], -tangent[0])
        norm = hypot(*normal)
        probe = Point(pt.x+normal[0]/norm, pt.y+normal[1]/norm)
        if not interior.covers(probe):
            angle += 180
        samples.append({
            "ref": f"D{index+7}", "resistor": f"R{index+9}",
            "x": round(pt.x, 6), "y": round(pt.y, 6),
            "angle": round((angle+180) % 360-180, 5),
            "arc_length_mm": round(s, 6),
        })
    return samples


def read_fixed_leds():
    legacy = json.loads((ROOT / "led_coords.json").read_text(encoding="utf-8"))
    fixed = legacy["leds"][:6]
    for item in fixed[:2]:
        assert list(source_to_board(item["source_pixel"])) == item["mm"]
    return fixed


def write_map(path, leds):
    data = {
        "revision": "C", "unit": "mm",
        "coordinates": "Front view; Edge.Cuts bounding-box origin; +X right, +Y down",
        "angle": "KiCad footprint angle in degrees, CCW viewed from front",
        "source": {"reference_number": 5, "file": "assets/kasumi_ref.png",
                   "mm_per_pixel": SCALE, "origin_mm": ORIGIN},
        "nominal_offset_mm": OFFSET, "band_width_mm": BAND_WIDTH,
        "track_via_setback_mm": SETBACK, "pitch_mm": round(path.length / LED_COUNT, 6),
        "path_mm": [[round(x, 6), round(y, 6)] for x, y in path.coords],
        "fixed_leds": read_fixed_leds(),
        "leds": leds,
    }
    COORDS.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def ellipse_kernel(mm):
    diameter = 2 * round(mm*PPMM/2) + 1
    return cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (diameter, diameter))


def artwork_raster(rgba, fixed):
    transform = np.array([[SCALE*PPMM, 0, ORIGIN[0]*PPMM],
                          [0, SCALE*PPMM, ORIGIN[1]*PPMM]])
    # Quantize the clean source first so drop shadows do not become contour ink.
    alpha = rgba[:, :, 3].astype(np.float32)/255
    rgb = rgba[:, :, :3].astype(np.float32)*alpha[:, :, None] + 255*(1-alpha[:, :, None])
    gray = cv2.cvtColor(rgb.astype(np.uint8), cv2.COLOR_BGR2GRAY)
    source_mask = (alpha >= 0.50).astype(np.uint8)
    source_edge = cv2.Canny(cv2.GaussianBlur(gray, (5, 5), 0.9), 37, 94)
    canvas = tuple(n*PPMM for n in BOARD)

    def warp(src, mode=cv2.INTER_LINEAR):
        return cv2.warpAffine(src, transform, canvas, flags=mode)

    body = warp(source_mask, cv2.INTER_NEAREST)
    tones = warp(gray)
    outlines = cv2.dilate(warp(source_edge, cv2.INTER_NEAREST), ellipse_kernel(0.17)) > 0
    silhouette_ink = body & ~cv2.erode(body, ellipse_kernel(0.22))
    ink = (((tones < 88) | outlines | silhouette_ink) & (body > 0)).astype(np.uint8)

    def pixels(points):
        return np.rint((np.array(points)*SCALE + ORIGIN)*PPMM).astype(np.int32)

    # Redraw the face inside the hairline at the original feature coordinates.
    # Thresholding the tiny source face otherwise joins eyelids to the fringe.
    face = [(456, 246), (463, 235), (474, 232), (485, 232), (498, 238), (514, 243),
            (529, 245), (543, 248), (553, 256), (553, 275), (547, 294), (537, 309),
            (522, 322), (504, 334), (491, 330), (477, 320), (466, 306), (459, 290),
            (453, 273), (452, 256)]
    cv2.fillPoly(ink, [pixels(face)], 0)
    face_lines = (
        (.20, [(460, 245), (465, 242), (471, 242), (477, 245)]),
        (.20, [(520, 248), (526, 245), (532, 245), (539, 247)]),
        (.28, [(451, 264), (455, 258), (461, 253), (468, 251), (475, 252), (482, 257)]),
        (.27, [(516, 267), (521, 261), (526, 257), (533, 256), (540, 258), (547, 264), (550, 270)]),
        (.20, [(456, 272), (460, 278), (467, 282), (474, 281)]),
        (.20, [(518, 272), (521, 279), (527, 283), (533, 285), (540, 283), (546, 278)]),
        (.24, [(460, 272), (461, 264), (465, 259), (472, 257), (479, 261), (482, 271), (478, 278)]),
        (.20, [(479, 252), (486, 254), (491, 259), (493, 265), (492, 271), (488, 277), (482, 281)]),
        (.24, [(522, 275), (523, 266), (529, 261), (535, 260), (543, 263), (547, 272), (543, 280)]),
        (.20, [(492, 283), (489, 287), (491, 289)]),
        (.22, [(483, 304), (493, 304), (503, 306), (511, 306), (508, 313), (502, 318),
               (495, 318), (488, 315), (484, 310), (483, 304)]),
        (.19, [(486, 309), (495, 311), (502, 311), (506, 310)]),
    )
    for width, line in face_lines:
        cv2.polylines(ink, [pixels(line)], False, 1, round(width*PPMM))

    reserved = np.zeros_like(ink)
    for item in fixed:
        x, y = item["mm"]
        if item["source_pixel"] is None:
            # Four native-ink four-point stars. A generous blank core exposes the lens.
            points = np.array([(0, -2.10), (.62, -.62), (2.10, 0), (.62, .62),
                               (0, 2.10), (-.62, .62), (-2.10, 0), (-.62, -.62)])
            cv2.fillPoly(ink, [np.round((points + (x, y))*PPMM).astype(np.int32)], 1)
        cv2.circle(reserved, (round(x*PPMM), round(y*PPMM)), round(0.81*PPMM), 1, -1)
    cv2.circle(reserved, (HOLE[0]*PPMM, HOLE[1]*PPMM), round(2.02*PPMM), 1, -1)
    # Close pinholes, reserve the optical cores, then drop hairlines and specks.
    ink = cv2.morphologyEx(ink, cv2.MORPH_CLOSE, ellipse_kernel(0.19))
    ink[reserved != 0] = 0
    ink = cv2.morphologyEx(ink, cv2.MORPH_OPEN, ellipse_kernel(0.19))
    return ink, tones, body, reserved


def artwork_vectors(rgba, fixed):
    ink, tones, body, reserved = artwork_raster(rgba, fixed)
    contours, hierarchy = cv2.findContours(ink, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_SIMPLE)
    for contour, relatives in zip(contours, hierarchy[0]):
        if relatives[3] != -1 or cv2.contourArea(contour) < 0.020*PPMM**2:
            continue
        holes = []
        child = relatives[2]
        while child != -1:
            boundary = contours[child]
            if cv2.contourArea(boundary) >= 0.022*PPMM**2:
                holes.append(cv2.approxPolyDP(boundary, 0.85, True)[:, 0, :]/PPMM)
            child = hierarchy[0][child][0]
        shell = cv2.approxPolyDP(contour, 0.85, True)[:, 0, :]/PPMM
        if len(shell) >= 3:
            shape = Polygon(shell, [hole for hole in holes if len(hole) >= 3]).buffer(0)
            yield from parts(shape)

    # A staggered halftone with permanent minimum-sized dots and white spacing.
    available = (body > 0) & (ink == 0) & (reserved == 0)
    free = cv2.distanceTransform(available.astype(np.uint8), cv2.DIST_L2, 5)/PPMM
    step = 0.44
    for row, y in enumerate(np.arange(0.2, BOARD[1], step*0.8660254)):
        for x in np.arange(0.2 + step/2*(row % 2), BOARD[0], step):
            iy, ix = round(y*PPMM), round(x*PPMM)
            if free[iy, ix] < 0.30 or not 94 <= tones[iy, ix] <= 216:
                continue
            radius = 0.086 + (216-int(tones[iy, ix]))/122 * 0.052
            yield Point(float(x), float(y)).buffer(radius, quad_segs=4)
