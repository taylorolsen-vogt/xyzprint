"""XYZprinting .3w print files: G-code in, encrypted .3w out (and back, for checking).

Format (da Vinci mini w+ and the other 'v2, not zipped' printers), as documented by the open-source
miniMover project (reality-boy/miniMover, MIT):
  0      "3DPFNKG13WTW", then bytes 1, 2, 0, 0
  16     big-endian word: offset to the zip marker, counted from the next byte, then that many zeros
  ...    "TagEJ256"
  ...    big-endian word: offset to the header, counted from the next byte
  ...    big-endian word: CRC-32 of the encrypted body, then zeros up to the header
  ...    header: the G-code's leading comment lines, PKCS7-padded, AES-128-CBC, key "@xyzprinting.com", IV 0
  8192   body: the whole G-code, PKCS7-padded, AES-256-ECB, key "@xyzprinting.com@xyzprinting.com"
The firmware reads a few header comments (machine, print time, layers, filament) and needs every G0 as G1.
AES runs through macOS's built-in /usr/bin/openssl, so nothing extra has to be installed.
"""
import re
import struct
import subprocess
import zlib

MAGIC = b"3DPFNKG13WTW"
BODY_OFFSET = 8192
HEADER_KEY = b"@xyzprinting.com"
BODY_KEY = b"@xyzprinting.com@xyzprinting.com"
OPENSSL = "/usr/bin/openssl"

# printers this module knows: model number -> file number written into the header
MODELS = {"dv1MW0C000": "da Vinci mini w+", "dv1MW0A000": "da Vinci mini w", "dv1MW0B000": "da Vinci mini wA",
          "dv1MX0A000": "da Vinci miniMaker"}
DEFAULT_MODEL = "dv1MW0C000"


def _aes(data, mode, key, decrypt=False):
    args = [OPENSSL, "enc", "-" + mode, "-nopad", "-K", key.hex()]
    if mode.endswith("cbc"):
        args += ["-iv", "00" * 16]
    if decrypt:
        args.append("-d")
    r = subprocess.run(args, input=data, capture_output=True)
    if r.returncode != 0:
        raise RuntimeError("openssl failed: " + r.stderr.decode(errors="ignore"))
    return r.stdout


def _pkcs7(data):
    # PKCS7-style padding to 16 bytes, exactly as miniMover writes it: a length already on a 16-byte boundary
    # gets no extra block (its buffer is only rounded up), so match that, as it is known to work on the printers.
    if len(data) % 16 == 0:
        return data
    n = 16 - (len(data) % 16)
    return data + bytes([n]) * n


def _unpad(data):
    n = data[-1] if data else 0
    return data[:-n] if 1 <= n <= 16 and data.endswith(bytes([n]) * n) else data


def _is_header_line(line):
    s = line.strip()
    return s == "" or s.startswith(";")


def prepare_gcode(gcode, model=DEFAULT_MODEL):
    """Return (processed G-code text, header length in bytes). Rewrites the header the way the firmware wants it."""
    lines = gcode.splitlines(keepends=True)
    info = {"print_time": 1, "facets": 50, "total_layers": 10, "total_filament": 1.0}
    # gather estimates anywhere in the file (PrusaSlicer writes its summary at the end)
    for ln in lines:
        if not ln.lstrip().startswith(";"):
            continue
        m = re.search(r"print_time = (\d+)", ln) or re.search(r"TIME:(\d+)", ln)
        if m:
            info["print_time"] = int(m.group(1))
        m = re.search(r"estimated printing time \(normal mode\) = (?:(\d+)d )?(?:(\d+)h )?(?:(\d+)m )?(\d+)s", ln)
        if m:
            d, h, mi, s = (int(x) if x else 0 for x in m.groups())
            info["print_time"] = ((d * 24 + h) * 60 + mi) * 60 + s
        m = re.search(r"total_layers = (\d+)", ln) or re.search(r"LAYER_COUNT:(\d+)", ln) or re.search(r"total layers count = (\d+)", ln)
        if m:
            info["total_layers"] = int(m.group(1))
        m = re.search(r"filament used \[mm\] = ([\d.]+)", ln) or re.search(r"total_filament = ([\d.]+)", ln)
        if m:
            info["total_filament"] = float(m.group(1))
    head = ("; filename = temp.3w\n; print_time = %d\n; machine = %s\n; facets = %d\n; total_layers = %d\n"
            "; version = 18020109\n; total_filament = %0.2f\n") % (info["print_time"], model, info["facets"],
                                                                   info["total_layers"], info["total_filament"])
    if not any(re.search(r"(total_layers = |LAYER_COUNT:|total layers count = )", ln) for ln in lines):
        info["total_layers"] = max(1, sum(1 for ln in lines if ln.startswith(";LAYER_CHANGE")))
        head = head.replace("; total_layers = 10\n", "; total_layers = %d\n" % info["total_layers"])
    out, header_len, in_header = [head], None, True
    skip = ("filename", "print_time", "machine", "facets", "total_layers", "version", "total_filament")
    for ln in lines:
        if in_header and _is_header_line(ln):
            if not any(k in ln for k in skip):
                out.append(ln)
            continue
        if in_header:
            in_header = False
            header_len = len("".join(out).encode())
        out.append(re.sub(r"^(\s*)[Gg]0(?=\D)", r"\1G1", ln))
    text = "".join(out)
    if not text.endswith("\n"):
        text += "\n"
    if header_len is None:
        header_len = len(text.encode())
    return text, header_len


def encode(gcode, model=DEFAULT_MODEL):
    """G-code text -> .3w bytes."""
    text, header_len = prepare_gcode(gcode, model)
    raw = text.encode()
    header = _aes(_pkcs7(raw[:header_len]), "aes-128-cbc", HEADER_KEY)
    body = _aes(_pkcs7(raw), "aes-256-ecb", BODY_KEY)
    out = bytearray(MAGIC + bytes([1, 2, 0, 0]))
    pos1 = len(out) + 4
    zip_off = ((pos1 + 4684 + 15) & ~15) - pos1
    out += struct.pack(">I", zip_off) + bytes(zip_off)
    out += b"TagEJ256"
    pos2 = len(out) + 4
    header_off = ((pos2 + 68 + 15) & ~15) - pos2
    out += struct.pack(">I", header_off)
    mark = len(out)
    out += struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF)
    out += bytes(header_off - (len(out) - mark))
    out += header
    if len(out) > BODY_OFFSET:
        raise ValueError("G-code header too long for a .3w file (%d bytes)" % len(out))
    out += bytes(BODY_OFFSET - len(out))
    out += body
    return bytes(out)


def decode(data):
    """.3w bytes -> (G-code text, info dict). Verifies the magic and the body CRC."""
    if data[:12] != MAGIC:
        raise ValueError("not a .3w file")
    version = data[13]
    if version != 2:
        raise ValueError("unsupported .3w version %d (only v2 files)" % version)
    (zip_off,) = struct.unpack(">I", data[16:20])
    p = 20 + zip_off
    marker = data[p:p + 8]
    if marker != b"TagEJ256":
        raise ValueError("unsupported .3w body type %r (zipped files are not handled)" % marker)
    p += 8
    (header_off,) = struct.unpack(">I", data[p:p + 4])
    (crc,) = struct.unpack(">I", data[p + 4:p + 8])
    body = data[BODY_OFFSET:]
    ok = (zlib.crc32(body) & 0xFFFFFFFF) == crc
    text = _unpad(_aes(body, "aes-256-ecb", BODY_KEY, decrypt=True)).decode(errors="replace")
    return text, {"crc_ok": ok, "version": version, "header_offset": header_off}
