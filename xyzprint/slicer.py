"""STL -> G-code with PrusaSlicer's command line and the da Vinci mini w+ profile.

PrusaSlicer is open source (Prusa Research, AGPL) and is the one piece not written here: slicing well is a big
job. Install it once with `brew install --cask prusaslicer`.
"""
import os
import shutil
import subprocess
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
PROFILE = os.path.join(HERE, "..", "profiles", "davinci_mini_wplus_pla.ini")
CANDIDATES = ["/Applications/PrusaSlicer.app/Contents/MacOS/PrusaSlicer",
              os.path.expanduser("~/Applications/PrusaSlicer.app/Contents/MacOS/PrusaSlicer")]


def find_prusaslicer():
    for c in CANDIDATES:
        if os.path.exists(c):
            return c
    return shutil.which("prusa-slicer") or shutil.which("PrusaSlicer")


def slice_stl(stl, out=None, brim_mm=0.0, supports=False, infill=None, extra=None, log=None):
    """Slice one STL (already in print orientation) centred on the bed. Returns the G-code path."""
    exe = find_prusaslicer()
    if not exe:
        raise RuntimeError("PrusaSlicer is not installed (brew install --cask prusaslicer).")
    out = out or os.path.join(tempfile.mkdtemp(prefix="xyzprint-"), os.path.splitext(os.path.basename(stl))[0] + ".gcode")
    args = [exe, "--export-gcode", "--load", os.path.abspath(PROFILE), "--center", "75,75",
            "--brim-width", str(brim_mm), "--output", out]
    if supports:
        args += ["--support-material", "--support-material-buildplate-only"]
    if infill is not None:
        args += ["--fill-density", "%d%%" % infill]
    args += list(extra or []) + [os.path.abspath(stl)]
    r = subprocess.run(args, capture_output=True, text=True)
    if log:
        log((r.stdout + r.stderr).strip()[-2000:])
    if r.returncode != 0 or not os.path.exists(out):
        raise RuntimeError("PrusaSlicer failed:\n" + (r.stderr or r.stdout)[-2000:])
    return out
