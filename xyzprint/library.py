"""Up next and history: which models still need printing, and which are done.

library.json (next to the package, not in git):
  done     {path: {"at": time, "how": "printed" | "marked", "job": jobs/ folder or null}}
  removed  [paths taken off the list]

A model moves to history when the safety net sees its print finish, or works out that it did when the printer went
quiet before the end (see Watch._ran_to_the_end in jobs.py), or when it's marked done by hand.
Deleting takes it off the list. Files in the user's print folder are never deleted (they are the user's own
models, often in another project); imported copies (imports/, which xyzprint owns) go to the Trash.
"""
import json
import os
import shutil
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FILE = os.path.join(ROOT, "library.json")
IMPORTS = os.path.join(ROOT, "imports")
TRASH = os.path.expanduser("~/.Trash")
_lock = threading.Lock()


def load():
    try:
        with open(FILE) as f:
            d = json.load(f)
    except (OSError, ValueError):
        d = {}
    d.setdefault("done", {})
    d.setdefault("removed", [])
    return d


def _save(d):
    tmp = FILE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(d, f, indent=1)
    os.replace(tmp, FILE)


def mark_done(path, how="printed", job=None, at=None):
    if not path:
        return
    with _lock:
        d = load()
        d["done"][path] = {"at": at or time.strftime("%Y-%m-%d %H:%M:%S"), "how": how, "job": job}
        _save(d)


def print_again(path):
    """Back to Up next."""
    with _lock:
        d = load()
        d["done"].pop(path, None)
        if path in d["removed"]:
            d["removed"].remove(path)
        _save(d)


def restore(path):
    """A file that was taken off the list was added again (e.g. imported again): show it."""
    with _lock:
        d = load()
        if path in d["removed"]:
            d["removed"].remove(path)
            _save(d)


def delete(path):
    """Take it off both lists. Imported copies go to the Trash; the user's own model files stay on disk."""
    trashed = False
    if os.path.abspath(path).startswith(IMPORTS + os.sep) and os.path.isfile(path):
        os.makedirs(TRASH, exist_ok=True)
        name, ext = os.path.splitext(os.path.basename(path))
        dst = os.path.join(TRASH, name + ext)
        n = 1
        while os.path.exists(dst):
            n += 1
            dst = os.path.join(TRASH, "%s %d%s" % (name, n, ext))
        shutil.move(path, dst)
        trashed = True
    with _lock:
        d = load()
        d["done"].pop(path, None)
        if not trashed and path not in d["removed"]:
            d["removed"].append(path)
        _save(d)
    return trashed


def split(files):
    """files (from the folder listing) -> (up next, history newest first)."""
    d = load()
    removed = set(d["removed"])
    by_path = {f["path"]: f for f in files}
    up = [f for f in files if f["path"] not in removed and f["path"] not in d["done"]]
    hist = []
    for path, info in d["done"].items():
        f = dict(by_path.get(path) or {"path": path, "name": os.path.basename(path), "missing": True})
        f.update(done_at=info["at"], how=info["how"], job=info.get("job"))
        hist.append(f)
    hist.sort(key=lambda f: f["done_at"], reverse=True)
    return up, hist
