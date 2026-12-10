"""xyzprint: print to an XYZprinting da Vinci mini w+ without XYZ's software.

  python3 -m xyzprint status                  printer state, temperatures, filament
  python3 -m xyzprint print FILE [--brim MM] [--supports]
                                              FILE = .stl (sliced first), .gcode or .3w
  python3 -m xyzprint slice FILE.stl [-o OUT.gcode] [--brim MM] [--supports]
  python3 -m xyzprint convert FILE.gcode [-o OUT.3w]      G-code -> .3w (no printer needed)
  python3 -m xyzprint decode FILE.3w [-o OUT.gcode]       .3w -> G-code (to check a file)
  python3 -m xyzprint resume-from FILE.gcode (--layer N | --z MM) [-o OUT.gcode]
                                              finish a stopped print: G-code from that layer on
  python3 -m xyzprint cancel | pause | resume | home | load | unload | cleared
  python3 -m xyzprint ui                      the browser app (http://127.0.0.1:8772)
  python3 -m xyzprint ports                   list USB serial ports
"""
import argparse
import json
import os
import sys

from . import threew
from .printer import Printer, find_ports, PrinterError
from .slicer import slice_stl


def default_folder():
    """Models folder: 'folder' in config.json next to this package (local, not in git), $XYZPRINT_FOLDER,
    or ~/xyzprint/models."""
    cfg = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "config.json")
    if os.path.exists(cfg):
        f = json.load(open(cfg)).get("folder")
        if f:
            return os.path.expanduser(f)
    return os.path.expanduser(os.environ.get("XYZPRINT_FOLDER", "~/xyzprint/models"))


def to_3w(path, brim=0.0, supports=False, log=print):
    ext = os.path.splitext(path)[1].lower()
    if ext == ".3w":
        return open(path, "rb").read()
    if ext == ".stl":
        log("slicing %s …" % os.path.basename(path))
        path = slice_stl(path, brim_mm=brim, supports=supports)
        log("sliced -> " + path)
    if ext in (".stl", ".gcode", ".gco", ".g"):
        return threew.encode(open(path, errors="replace").read())
    raise SystemExit("unknown file type: " + path)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="xyzprint", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", help="USB serial port (default: first /dev/cu.usbmodem*)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("ports")
    sub.add_parser("status")
    for name in ("print", "slice"):
        p = sub.add_parser(name)
        p.add_argument("file")
        p.add_argument("--brim", type=float, default=0.0)
        p.add_argument("--supports", action="store_true")
        p.add_argument("-o", "--output")
    for name in ("convert", "decode"):
        p = sub.add_parser(name)
        p.add_argument("file")
        p.add_argument("-o", "--output")
    r = sub.add_parser("resume-from")
    r.add_argument("file")
    r.add_argument("--layer", type=int)
    r.add_argument("--z", type=float, help="height of the part now (mm): resumes at the nearest layer")
    r.add_argument("-o", "--output")
    for name in ("cancel", "pause", "resume", "home", "load", "unload", "cleared"):
        sub.add_parser(name)
    u = sub.add_parser("ui")
    u.add_argument("--folder", default=None, help="folder of models to list (default: config.json 'folder', "
                   "$XYZPRINT_FOLDER, or ~/xyzprint/models)")
    u.add_argument("--port-number", type=int, default=8772)
    a = ap.parse_args(argv)

    try:
        if a.cmd == "ports":
            print("\n".join(find_ports()) or "no USB serial ports")
        elif a.cmd == "slice":
            print(slice_stl(a.file, a.output, a.brim, a.supports))
        elif a.cmd == "convert":
            out = a.output or os.path.splitext(a.file)[0] + ".3w"
            open(out, "wb").write(threew.encode(open(a.file, errors="replace").read()))
            print(out)
        elif a.cmd == "decode":
            text, info = threew.decode(open(a.file, "rb").read())
            out = a.output or os.path.splitext(a.file)[0] + ".decoded.gcode"
            open(out, "w").write(text)
            print(out, json.dumps(info))
        elif a.cmd == "resume-from":
            from .resume import resume_gcode
            text, info = resume_gcode(open(a.file, errors="replace").read(), a.layer, a.z)
            out = a.output or "%s.from-layer-%d.gcode" % (os.path.splitext(a.file)[0], info["layer"])
            open(out, "w").write(text)
            print(out, json.dumps(info))
        elif a.cmd == "ui":
            from .web import serve
            serve(a.folder or default_folder(), a.port_number, a.port)
        else:
            with Printer(a.port, log=print) as p:
                if a.cmd == "status":
                    s = p.query()
                    s.pop("raw", None)
                    print(json.dumps(s, indent=1))
                elif a.cmd == "print":
                    data = to_3w(a.file, a.brim, a.supports)
                    p.upload_and_print(data, progress=lambda f: print("\rupload %3d%%" % (f * 100), end="", flush=True))
                    print("\nsent; the printer is printing on its own now.")
                else:
                    {"cancel": p.cancel, "pause": p.pause, "resume": p.resume, "home": p.home,
                     "load": p.load_filament, "unload": p.unload_filament, "cleared": p.bed_cleared}[a.cmd]()
                    print("ok")
    except (PrinterError, RuntimeError, ValueError) as e:
        print("error:", e, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
