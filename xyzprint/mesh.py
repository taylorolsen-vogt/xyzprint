"""STL read / transform / write in plain Python (no numpy), so the model view's rotate and scale are applied to
the very file that gets sliced: what you see on the plate is what prints.

Transform = {"rot": [rx, ry, rz] in degrees (multiples of 90), applied X then Y then Z, "scale": s}.
The slicer then centres the result on the bed and sets it on the plate, exactly like the viewer does.
"""
import math
import struct


def read_stl(path):
    data = open(path, "rb").read()
    if data[:5] == b"solid" and b"facet" in data[:1024]:
        tri, cur = [], []
        for line in data.decode(errors="ignore").splitlines():
            parts = line.split()
            if parts[:1] == ["vertex"]:
                cur.append(tuple(float(v) for v in parts[1:4]))
                if len(cur) == 3:
                    tri.append(cur)
                    cur = []
        return tri
    (n,) = struct.unpack("<I", data[80:84])
    tri = []
    for i in range(n):
        o = 84 + 50 * i + 12
        v = struct.unpack("<9f", data[o:o + 36])
        tri.append([v[0:3], v[3:6], v[6:9]])
    return tri


def _rot(axis, deg):
    c, s = round(math.cos(math.radians(deg)), 12), round(math.sin(math.radians(deg)), 12)
    if axis == 0:
        return ((1, 0, 0), (0, c, -s), (0, s, c))
    if axis == 1:
        return ((c, 0, s), (0, 1, 0), (-s, 0, c))
    return ((c, -s, 0), (s, c, 0), (0, 0, 1))


def _mul(a, b):
    return tuple(tuple(sum(a[i][k] * b[k][j] for k in range(3)) for j in range(3)) for i in range(3))


def matrix(transform):
    rx, ry, rz = (transform or {}).get("rot", [0, 0, 0])
    s = float((transform or {}).get("scale", 1.0))
    m = _mul(_rot(2, rz), _mul(_rot(1, ry), _rot(0, rx)))     # X first, then Y, then Z
    return tuple(tuple(v * s for v in row) for row in m)


def is_identity(transform):
    t = transform or {}
    return not any(t.get("rot", [0, 0, 0])) and float(t.get("scale", 1.0)) == 1.0


def transform_stl(src, dst, transform):
    m = matrix(transform)
    tri = read_stl(src)
    out = bytearray(b"xyzprint transformed".ljust(80, b" ") + struct.pack("<I", len(tri)))
    det = (m[0][0] * (m[1][1] * m[2][2] - m[1][2] * m[2][1]) - m[0][1] * (m[1][0] * m[2][2] - m[1][2] * m[2][0])
           + m[0][2] * (m[1][0] * m[2][1] - m[1][1] * m[2][0]))
    for t in tri:
        p = [tuple(sum(m[i][k] * v[k] for k in range(3)) for i in range(3)) for v in t]
        if det < 0:
            p = [p[0], p[2], p[1]]
        a, b, c = p
        ux, uy, uz = b[0] - a[0], b[1] - a[1], b[2] - a[2]
        vx, vy, vz = c[0] - a[0], c[1] - a[1], c[2] - a[2]
        n = (uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx)
        ln = math.sqrt(sum(x * x for x in n)) or 1.0
        out += struct.pack("<3f", *(x / ln for x in n)) + struct.pack("<9f", *a, *b, *c) + b"\0\0"
    open(dst, "wb").write(out)
    return dst


def bounds(path, transform=None):
    m = matrix(transform)
    lo, hi = [1e9] * 3, [-1e9] * 3
    for t in read_stl(path):
        for v in t:
            p = [sum(m[i][k] * v[k] for k in range(3)) for i in range(3)]
            lo = [min(lo[i], p[i]) for i in range(3)]
            hi = [max(hi[i], p[i]) for i in range(3)]
    return [hi[i] - lo[i] for i in range(3)]
