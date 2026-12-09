"""The app's local server: http://127.0.0.1:8772 (the Mac app is a window onto it; it also works in a browser).

Pages: ui/index.html (model view on the build plate, slice preview, printer status and controls).
API:
  GET  /api/files                 models in the print folder and in imports/
  GET  /api/model?path=           an STL, for the model view
  POST /api/import?name=          save a dropped/opened file into imports/ (next to the package)
  POST /api/slice  {path, transform, brim, supports}     slice only -> estimates + toolpath preview
  GET  /api/gcode                 the last sliced G-code (for the preview)
  POST /api/print  {path, transform, brim, supports}     slice if needed, convert, upload, print
  GET  /api/status                printer status + current job
  POST /api/action {cmd}          cancel / pause / resume / home / load / unload / cleared
Local only (binds 127.0.0.1). One USB operation at a time; slicing and printing run in a background thread.
"""
import json
import os
import re
import tempfile
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs, unquote

from . import threew, mesh
from .printer import Printer, PrinterError, find_ports
from .slicer import slice_stl, find_prusaslicer

HERE = os.path.dirname(os.path.abspath(__file__))
IMPORTS = os.path.join(os.path.dirname(HERE), "imports")
USB = threading.Lock()
JOB = {"active": False, "kind": None, "file": None, "step": "", "pct": 0, "log": [], "error": None,
       "sliced": None, "estimate": None}
SLICED = {"key": None, "gcode": None}


def log(msg):
    JOB["log"].append(time.strftime("%H:%M:%S ") + msg)
    del JOB["log"][:-200]


def list_files(folder):
    out = []
    for base, label in ((folder, ""), (IMPORTS, "imported/")):
        if not os.path.isdir(base):
            continue
        for root, _, files in os.walk(base):
            for f in sorted(files):
                if os.path.splitext(f)[1].lower() in (".stl", ".gcode", ".3w"):
                    p = os.path.join(root, f)
                    rel = label + os.path.relpath(p, base)
                    is_bin = rel.startswith("bins" + os.sep)
                    out.append({"path": p, "name": rel, "size_kb": round(os.path.getsize(p) / 1024),
                                "brim": 8 if is_bin else 0, "supports": is_bin})
    return sorted(out, key=lambda d: (d["name"].startswith("imported/"), d["name"]))


def estimate(gcode_path):
    est, layers = {}, 0
    with open(gcode_path, errors="ignore") as f:
        for line in f:
            if not line.startswith(";"):
                continue
            if line.startswith(";LAYER_CHANGE"):
                layers += 1
            m = re.search(r"estimated printing time \(normal mode\) = (.+)", line)
            if m:
                est["time"] = m.group(1).strip()
            m = re.search(r"filament used \[mm\] = ([\d.]+)", line)
            if m:
                est["filament_m"] = round(float(m.group(1)) / 1000, 2)
            m = re.search(r"filament used \[g\] = ([\d.]+)", line)
            if m:
                est["filament_g"] = round(float(m.group(1)), 1)
            m = re.search(r"total layers count = (\d+)", line)
            if m:
                est["layers"] = int(m.group(1))
    if layers and "layers" not in est:
        est["layers"] = layers
    return est


def _key(path, transform, brim, supports):
    return json.dumps([path, os.path.getmtime(path), transform, brim, supports], sort_keys=True)


def do_slice(path, transform, brim, supports):
    """Slice with the view's transform; reuse the last result if nothing changed. Returns the G-code path."""
    key = _key(path, transform, brim, supports)
    if SLICED["key"] == key and SLICED["gcode"] and os.path.exists(SLICED["gcode"]):
        return SLICED["gcode"]
    src = path
    if not mesh.is_identity(transform):
        src = os.path.join(tempfile.mkdtemp(prefix="xyzprint-"), os.path.basename(path))
        mesh.transform_stl(path, src, transform)
        log("applied rotation %s, scale %s" % (transform.get("rot"), transform.get("scale")))
    JOB["step"] = "slicing"
    log("slicing %s (brim %s mm, supports %s)" % (os.path.basename(path), brim, "on" if supports else "off"))
    out = slice_stl(src, brim_mm=brim, supports=supports)
    SLICED.update(key=key, gcode=out)
    JOB["estimate"] = estimate(out)
    log("sliced: %s" % ", ".join("%s %s" % kv for kv in JOB["estimate"].items()))
    return out


def run_job(kind, path, transform, brim, supports, port):
    JOB.update(active=True, kind=kind, file=os.path.basename(path), step="preparing", pct=0, error=None)
    try:
        ext = os.path.splitext(path)[1].lower()
        gcode = None
        if ext == ".stl":
            gcode = do_slice(path, transform, brim, supports)
            JOB["sliced"] = os.path.basename(path)
        elif ext in (".gcode", ".gco", ".g"):
            gcode = path
            JOB["estimate"] = estimate(path)
            SLICED.update(key=None, gcode=path)
        if kind == "slice":
            JOB["step"] = "sliced: see Preview"
            return
        if ext == ".3w":
            data = open(path, "rb").read()
        else:
            JOB["step"] = "converting"
            data = threew.encode(open(gcode, errors="replace").read())
            log("converted to .3w (%d KB)" % (len(data) // 1024))
        JOB["step"] = "uploading"
        with USB, Printer(port, log=log) as p:
            p.upload_and_print(data, progress=lambda f: JOB.update(pct=round(f * 100)))
        JOB["step"] = "sent: the printer is printing"
        log("upload finished; printing")
    except Exception as e:  # noqa: BLE001  (shown in the app)
        JOB["error"] = str(e)
        JOB["step"] = "failed"
        log("error: " + str(e))
        traceback.print_exc()
    finally:
        JOB["active"] = False


def serve(folder, port_number=8772, usb_port=None):
    folder = os.path.abspath(folder)
    os.makedirs(IMPORTS, exist_ok=True)
    os.makedirs(folder, exist_ok=True)
    allowed = (folder + os.sep, IMPORTS + os.sep)

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, body, ctype, code=200):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, obj, code=200):
            self._send(json.dumps(obj).encode(), "application/json", code)

        def _path_ok(self, p):
            p = os.path.abspath(p or "")
            return p if p.startswith(allowed) and os.path.isfile(p) else None

        def do_GET(self):
            u = urlparse(self.path)
            q = parse_qs(u.query)
            if u.path in ("/", "/index.html"):
                self._send(open(os.path.join(HERE, "ui", "index.html"), "rb").read(), "text/html; charset=utf-8")
            elif u.path == "/api/files":
                self._json({"folder": folder, "files": list_files(folder), "slicer": find_prusaslicer()})
            elif u.path == "/api/model":
                p = self._path_ok(unquote(q.get("path", [""])[0]))
                if not p:
                    return self._json({"error": "not allowed"}, 400)
                self._send(open(p, "rb").read(), "application/octet-stream")
            elif u.path == "/api/gcode":
                g = SLICED.get("gcode")
                if not g or not os.path.exists(g):
                    return self._json({"error": "nothing sliced yet"}, 404)
                self._send(open(g, "rb").read(), "text/plain; charset=utf-8")
            elif u.path == "/api/status":
                st, ports = None, find_ports()
                if ports and not JOB["active"] and USB.acquire(timeout=0.2):
                    try:
                        with Printer(usb_port, timeout=3) as p:
                            st = p.query()
                            st.pop("raw", None)
                    except Exception as e:  # noqa: BLE001
                        st = {"error_msg": str(e)}
                    finally:
                        USB.release()
                self._json({"printer": st, "ports": ports, "job": JOB})
            else:
                self._json({"error": "not found"}, 404)

        def do_POST(self):
            u = urlparse(self.path)
            raw = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            if u.path == "/api/import":
                name = os.path.basename(unquote(parse_qs(u.query).get("name", ["model.stl"])[0]))
                if os.path.splitext(name)[1].lower() not in (".stl", ".gcode", ".3w"):
                    return self._json({"error": "only .stl, .gcode or .3w"}, 400)
                dst = os.path.join(IMPORTS, name)
                open(dst, "wb").write(raw)
                log("imported " + name)
                return self._json({"path": dst})
            body = json.loads(raw or b"{}")
            if u.path in ("/api/slice", "/api/print"):
                if JOB["active"]:
                    return self._json({"error": "busy: " + JOB["step"]}, 409)
                p = self._path_ok(body.get("path"))
                if not p:
                    return self._json({"error": "file not in the print folder or imports"}, 400)
                JOB["log"] = JOB["log"][-50:]
                kind = "slice" if u.path == "/api/slice" else "print"
                threading.Thread(target=run_job, args=(kind, p, body.get("transform") or {}, float(body.get("brim", 0)),
                                                       bool(body.get("supports")), usb_port), daemon=True).start()
                self._json({"started": kind})
            elif u.path == "/api/action":
                cmd = body.get("cmd")
                try:
                    with USB, Printer(usb_port, log=log) as pr:
                        {"cancel": pr.cancel, "pause": pr.pause, "resume": pr.resume, "home": pr.home,
                         "load": pr.load_filament, "unload": pr.unload_filament, "cleared": pr.bed_cleared,
                         "load_done": pr.load_done, "unload_done": pr.unload_done}[cmd]()
                    log(cmd + ": ok")
                    self._json({"ok": True})
                except (PrinterError, KeyError, OSError) as e:
                    log("%s failed: %s" % (cmd, e))
                    self._json({"error": str(e)}, 500)
            else:
                self._json({"error": "not found"}, 404)

    srv = ThreadingHTTPServer(("127.0.0.1", port_number), H)
    print("xyzprint on http://127.0.0.1:%d  (files from %s)" % (port_number, folder), flush=True)
    srv.serve_forever()
