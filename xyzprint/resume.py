"""Finish a print that stopped part-way: G-code that starts at a given layer of an already-sliced file.

The part stays on the bed. The printer re-homes X and Y first, so the nozzle is at the corner (X0 Y0) and
away from the part before Z homes; then it heats, primes at the corner well above the bed, moves over the
part, lowers to the layer and carries on with the original G-code from that layer.

Only safe when the part is clear of the X0 Y0 corner (checked) and the printer homes Z at the corner.
"""
import re

LAYER = re.compile(r"^;LAYER_CHANGE\s*$")
ZLINE = re.compile(r"^;Z:([\d.]+)")
EVAL = re.compile(r"\bE(-?[\d.]+)")
XY = re.compile(r"^G[01]\b.*\bX([\d.]+).*\bY([\d.]+)")


def layers(gcode_lines):
    """[(line_index, z)] for each ;LAYER_CHANGE, numbered from layer 1."""
    out = []
    for i, line in enumerate(gcode_lines):
        if LAYER.match(line):
            for j in range(i + 1, min(i + 4, len(gcode_lines))):
                m = ZLINE.match(gcode_lines[j])
                if m:
                    out.append((i, float(m.group(1))))
                    break
    return out


def footprint(gcode_lines):
    xs, ys = [], []
    for line in gcode_lines:
        m = XY.match(line)
        if m and EVAL.search(line.split(";")[0]):
            xs.append(float(m.group(1)))
            ys.append(float(m.group(2)))
    return min(xs), max(xs), min(ys), max(ys)


def resume_gcode(text, layer=None, z=None, temp=None, clearance=5.0):
    """G-code that continues `text` from layer number `layer` (1 = first) or from the layer at height `z`.
    temp: nozzle °C; by default the last temperature the file set before the cut (what the print was using)."""
    lines = text.splitlines()
    ls = layers(lines)
    if not ls:
        raise ValueError("no ;LAYER_CHANGE markers: slice with PrusaSlicer")
    if layer is None:
        if z is None:
            raise ValueError("give a layer or a height")
        layer = min(range(len(ls)), key=lambda k: abs(ls[k][1] - z)) + 1
    if not 1 <= layer <= len(ls):
        raise ValueError("layer must be 1..%d" % len(ls))
    start, lz = ls[layer - 1]

    x0, x1, y0, y1 = footprint(lines)
    if x0 < 15 and y0 < 15:
        raise ValueError("the part reaches the X0 Y0 corner, where the nozzle homes: not safe to resume")

    # state at the cut: last E, fan, first XY move of the layer
    e, fan, file_temp = 0.0, "M107", None
    for line in lines[:start]:
        code = line.split(";")[0].strip()
        if code.startswith(("M104", "M109")):
            m = re.search(r"\bS(\d+)", code)
            if m and int(m.group(1)) > 0:
                file_temp = int(m.group(1))
        elif code.startswith(("G0", "G1")):
            m = EVAL.search(code)
            if m:
                e = float(m.group(1))
        elif code.startswith("G92"):
            m = EVAL.search(code)
            if m:
                e = float(m.group(1))
        elif code.startswith(("M106", "M107")):
            fan = code
    first_xy = None
    for line in lines[start:]:
        m = XY.match(line.split(";")[0])
        if m:
            first_xy = (float(m.group(1)), float(m.group(2)))
            break

    temp = temp or file_temp or 210
    head = [
        "; xyzprint resume: layer %d of %d (Z %.2f)" % (layer, len(ls), lz),
        "M104 S%d" % temp,
        "G21",
        "G90",
        "M82",
        "G28 X0 Y0 ;home X and Y first: nozzle to the corner, away from the part",
        "G28 Z0 ;then Z, at the corner",
        "G1 Z%.2f F1200 ;up above the part" % (lz + clearance),
        "M109 S%d" % temp,
        "G92 E0",
        "G1 F200 E3 ;prime at the corner",
        "G92 E%.5f" % e,
        fan,
        "G1 X%.3f Y%.3f F3000 ;over the part" % first_xy,
        "G1 Z%.2f F600 ;down to the layer" % lz,
    ]
    return "\n".join(head + lines[start:]) + "\n", {"layer": layer, "layers": len(ls), "z": lz,
                                                     "footprint": (x0, x1, y0, y1)}
