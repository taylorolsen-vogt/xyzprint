"""Safety net for prints: a black box per print, where the print is now, and what to do when it stops.

Every print gets a folder in jobs/ (next to the package, not in git):
  print.gcode   the G-code that was sent
  source.gcode  the full G-code of the part (the same file, or the original one for a resumed print)
  job.json      name, start time, layer table, and how the print ended
  status.jsonl  the printer's status every few seconds while it printed

The watcher reads each status and decides whether the print is going, finished or stopped. A print counts as
stopped when the printer reports an error, a fatal state, a job that ends early, or a stall (it says "printing"
but its percent stops moving). Then it saves the layer to resume from and sends an alert.

Where the print is: the printer only reports a percent (and minutes). On 12/10 two prints fit one rule: the
percent is the filament fed so far (net of retractions) over the total in the .3w header. The print that froze
said 74%, which is the start of layer 19 by this rule (74.2%); the resumed print, whose header still carried the
whole part's total, finished just after showing 13% (the rule says 15.5% at the end). Two prints, and the
printer's percent moves in jumps, so the layer is an estimate: check the part before resuming.
"""
import json
import os
import re
import subprocess
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
JOBS = os.path.join(ROOT, "jobs")
CURRENT = os.path.join(JOBS, "current.json")

PRINTING = (9502, 9505)
FATAL = (9517, 9533)
ENDED = (9508, 9509, 9510)
CANCELLED = (9512, 9602)
IDLE = 9511
DONE_PCT = 97
NO_PORT = "no answer"   # recorded when the printer's USB port isn't there at all
IDLE_WAIT_S = 60    # an unexplained end: a finished print goes from idle to 9509 "finished", a power cycle doesn't
BLIND_S = 600       # silent longer than this before the end: we can't tell how the print ended


# ── where the print is ──
def header_filament(gcode_text):
    """The total filament (mm) the .3w header will carry: PrusaSlicer's "filament used [mm]" (see threew.py)."""
    m = re.search(r"filament used \[mm\] = ([\d.]+)", gcode_text) or re.search(r"total_filament = ([\d.]+)", gcode_text)
    return float(m.group(1)) if m else None


def _net_filament(gcode_text):
    """([(layer number index, z, net mm fed when the layer starts)], net mm fed by the end of the file)."""
    rows, last, net = [], 0.0, 0.0
    pending = None
    for line in gcode_text.splitlines():
        if line.startswith(";LAYER_CHANGE"):
            pending = {"z": None, "e": net}
            rows.append(pending)
            continue
        if pending is not None and pending["z"] is None and line.startswith(";Z:"):
            pending["z"] = float(line[3:])
            continue
        code = line.split(";")[0]
        m = re.search(r"\bE(-?[\d.]+)", code)
        if not m:
            continue
        if code.startswith("G92"):
            last = float(m.group(1))
        elif code.startswith(("G0", "G1")):
            e = float(m.group(1))
            net += e - last
            last = e
    return rows, net


def layer_table(gcode_text, first_layer=1):
    """[{layer, z, pct}] for each ;LAYER_CHANGE: pct = filament fed so far (net of retractions) as a share of the
    header's total, which is what the printer's percent appears to be (see the module notes). Layers are
    numbered from first_layer (a resumed file starts part-way up; its header total is still the whole part's)."""
    rows, net = _net_filament(gcode_text)
    total = header_filament(gcode_text) or net or 1.0
    return [{"layer": first_layer + i, "z": r["z"], "pct": round(100.0 * r["e"] / total, 2)} for i, r in enumerate(rows)]


def end_pct(gcode_text):
    """The percent the printer shows when it reaches the end of this file: about 100 for a whole print, but only the
    remaining share for a resumed one (its header still carries the whole part's filament)."""
    _, net = _net_filament(gcode_text)
    total = header_filament(gcode_text) or net or 1.0
    return min(100.0, round(100.0 * net / total, 2))


def layer_at(table, pct):
    """The layer the printer was on at this percent (the last layer that had started)."""
    if not table or pct is None:
        return None
    row = table[0]
    for r in table:
        if r["pct"] <= pct + 1e-9:
            row = r
        else:
            break
    return row


def _read_json(path):
    with open(path) as f:
        return json.load(f)


def _write(path, text):
    with open(path, "w") as f:
        f.write(text)


# ── alerts ──
def _config():
    try:
        return _read_json(os.path.join(ROOT, "config.json"))
    except (OSError, ValueError):
        return {}


def _osa(script):
    try:
        subprocess.run(["osascript", "-e", script], timeout=20, capture_output=True)
    except (OSError, subprocess.SubprocessError):
        pass


def _q(s):
    return '"' + str(s).replace("\\", "\\\\").replace('"', '\\"') + '"'


def alert(title, text):
    """Mac notification, plus an iMessage when config.json has "alert_imessage": "<phone or Apple ID>"."""
    def go():
        _osa("display notification %s with title %s sound name \"Basso\"" % (_q(text), _q(title)))
        to = _config().get("alert_imessage")
        if to:
            _osa('tell application "Messages" to send %s to participant %s of (1st account whose service type = iMessage)'
                 % (_q(title + ": " + text), _q(to)))
    threading.Thread(target=go, daemon=True).start()


# ── the black box ──
class Job:
    def __init__(self, folder):
        self.folder = folder
        self.info = _read_json(os.path.join(folder, "job.json"))

    @classmethod
    def create(cls, name, gcode_text, source_text=None, first_layer=1, parent=None, model=None,
               error_before=None):
        os.makedirs(JOBS, exist_ok=True)
        stem = re.sub(r"[^\w.-]+", "_", os.path.splitext(name)[0])[:60]
        folder = base = os.path.join(JOBS, time.strftime("%Y%m%d-%H%M%S-") + stem)
        n = 1
        while os.path.exists(folder):
            n += 1
            folder = "%s-%d" % (base, n)
        os.makedirs(folder)
        _write(os.path.join(folder, "print.gcode"), gcode_text)
        _write(os.path.join(folder, "source.gcode"), source_text or gcode_text)
        info = {"name": name, "started": time.strftime("%Y-%m-%d %H:%M:%S"), "first_layer": first_layer,
                "layers": layer_table(gcode_text, first_layer), "parent": parent, "end": None,
                "model": model, "end_pct": end_pct(gcode_text), "error_before": error_before}
        info["total_layers"] = len(layer_table(source_text or gcode_text))
        _write(os.path.join(folder, "job.json"), json.dumps(info, indent=1))
        _write(CURRENT, json.dumps({"folder": folder}))
        return cls(folder)

    @classmethod
    def current(cls):
        try:
            return cls(_read_json(CURRENT)["folder"])
        except (OSError, ValueError, KeyError):
            return None

    @classmethod
    def latest(cls):
        if not os.path.isdir(JOBS):
            return None
        dirs = sorted(d for d in os.listdir(JOBS) if os.path.isfile(os.path.join(JOBS, d, "job.json")))
        return cls(os.path.join(JOBS, dirs[-1])) if dirs else None

    def save(self):
        _write(os.path.join(self.folder, "job.json"), json.dumps(self.info, indent=1))

    def record(self, status):
        with open(os.path.join(self.folder, "status.jsonl"), "a") as f:
            f.write(json.dumps(dict(status, t=time.strftime("%Y-%m-%d %H:%M:%S"))) + "\n")

    def source(self):
        with open(os.path.join(self.folder, "source.gcode")) as f:
            return f.read()

    def summary(self):
        i = self.info
        return {"name": i["name"], "started": i["started"], "first_layer": i["first_layer"],
                "total_layers": i.get("total_layers"), "end": i.get("end"), "folder": self.folder,
                "model": i.get("model")}


# ── the watcher ──
class Watch:
    """Feed it every status (None when the printer doesn't answer). It keeps the last good position and decides
    when a print has finished or stopped."""

    def __init__(self, job=None, now=time.time):
        self.now = now
        self.lock = threading.Lock()
        self.user_cancelled = False
        self._reset(job)

    def _reset(self, job):
        self.job = job
        self.last_pct, self.last_change, self.started_at = None, self.now(), self.now()
        self.seen_printing = False
        self.silent_since = None
        self.silent_alerted = None  # when we last told the user the printer isn't answering
        self.port_gone_since = None # when the printer's USB port disappeared (switched off or unplugged)
        self.eta = None             # when the printer last said it would be done (its own time left)
        self.hot = False            # the print has had the heater on
        self.heater_off = False     # ...and then switched it off itself, with no error: its last lines ran
        self.idle_since, self.idle_after = None, (None, False)
        self.last_seen = None       # the last status or silence we recorded, answered or not
        self.errors_at_start = job.info.get("error_before") if job else None
        self.position = None        # {layer, z, pct}
        if job:
            self._restore(job)

    def _restore(self, job):
        """After a server restart mid-print: pick up where the black box left off, so the end is still judged right."""
        try:
            with open(os.path.join(job.folder, "status.jsonl")) as f:
                rows = [json.loads(line) for line in f if line.strip()]
        except (OSError, ValueError):
            return
        for r in rows:
            try:
                at = time.mktime(time.strptime(r["t"], "%Y-%m-%d %H:%M:%S"))
            except (KeyError, ValueError):
                at = self.now()
            self._track(r, at)
            if r.get("state_code") in PRINTING:
                self.seen_printing = True
                if r.get("progress_pct") is not None and (self.last_pct is None or r["progress_pct"] > self.last_pct):
                    self.last_pct = r["progress_pct"]
            if self.errors_at_start is None and r.get("state_code") is not None:
                self.errors_at_start = r.get("error") or "0"
        if self.last_pct is not None:
            self.position = layer_at(job.info["layers"], self.last_pct + 0.99) or self.position

    def _track(self, st, at):
        """Keep the times that let us judge an end we didn't see: how long the printer has been silent (counted from
        the black box after a restart, not from the restart), when its port vanished, and its own finish time.
        Returns when the silence before this status began (None if there wasn't any)."""
        if self.last_seen is not None and at - self.last_seen > BLIND_S:
            # nobody was watching (app closed, Mac asleep): it may have been switched off any time since
            self.silent_since = self.silent_since or self.last_seen
            self.port_gone_since = self.port_gone_since or self.last_seen
        self.last_seen = at
        was_silent = self.silent_since
        if st is None or st.get("error_msg"):
            self.silent_since = self.silent_since or at
            msg = (st or {}).get("error_msg", NO_PORT)
            if self.port_gone_since is None and (msg == NO_PORT or "not configured" in msg):
                self.port_gone_since = at
            return was_silent
        self.silent_since = None
        if st.get("state_code") in PRINTING:
            self.port_gone_since = None
            # the end G-code starts with M104 S0. Every finished print in the logs shows it (12/10-12/12); a jam also
            # cuts the heater, but with an error. The percent can't be used alone: it moves in steps of about 27 KB
            # of G-code, so a small print jumps 0, 36, 73 and ends without showing 97.
            target = st.get("nozzle_target_c")
            if target:
                self.hot, self.heater_off = True, False
            elif target == 0 and self.hot and (st.get("error") or "0") in ("0", self.errors_at_start):
                self.heater_off = True
            if st.get("remaining_min") and st.get("progress_pct"):
                self.eta = at + 60 * st["remaining_min"]
        return was_silent

    def _ran_to_the_end(self, code, t):
        """The print ended while we couldn't see it. Did the printer have the time it said it needed? It can only have
        been cut short by switching it off (it comes back idle) after its port vanished."""
        if self.eta is None:
            return False
        powered_until = self.port_gone_since if code == IDLE and self.port_gone_since else t
        return powered_until >= self.eta

    def start(self, job):
        with self.lock:
            self.user_cancelled = False
            self._reset(job)

    def cancelled_by_user(self):
        self.user_cancelled = True

    def _stall_limit_s(self):
        """5 minutes, or 3x the time one percent has been taking (slow prints move their percent slowly)."""
        if not self.last_pct:
            return 1200                 # the first percent can take a while (heating, a big first layer)
        per_pct = (self.last_change - self.started_at) / self.last_pct
        return max(300, 3 * per_pct)

    def _done_pct(self):
        """At or past this percent the printer has fed (nearly) the whole file: the print is done."""
        job = self.job
        if job.info.get("end_pct") is None:
            try:
                with open(os.path.join(job.folder, "print.gcode"), errors="replace") as f:
                    job.info["end_pct"] = end_pct(f.read())
            except OSError:
                return DONE_PCT
        # 3 points of slack: the percent moves in jumps, and the last one shown can fall short of the end
        # (12/10: the rail resume ended showing 13% for a file that ends at 15.5%; the pan resume 25% for 25.7%)
        return min(DONE_PCT, job.info["end_pct"] - 3)

    def _end(self, kind, reason=None, advice=None, at=None):
        job = self.job
        pos = self.position or (job.info["layers"][0] if job.info["layers"] else None)
        end = {"kind": kind, "at": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(at)), "reason": reason, "advice": advice,
               "pct": self.last_pct, "model": job.info.get("model"), "folder": job.folder}
        if kind == "stopped" and pos:
            end.update(layer=pos["layer"], z=pos["z"])
        job.info["end"] = end
        job.save()
        try:
            os.remove(CURRENT)
        except OSError:
            pass
        self.job = None
        if kind == "stopped":
            where = (" at layer %d of %d (%.1f mm)" % (pos["layer"], job.info["total_layers"], pos["z"])) if pos else ""
            alert("Print stopped: " + job.info["name"], "%s%s. %s" % (reason, where, advice or ""))
        elif kind == "finished":
            alert("Print finished", job.info["name"] + (": " + reason if reason else ""))
        elif kind == "not started":
            alert("PRINT DID NOT START: " + job.info["name"], "%s. %s" % (reason, advice or ""))
        elif kind == "unseen":
            alert("Print ended: check it", "%s: %s. %s" % (job.info["name"], reason, advice))
        return end

    def update(self, st):
        """Returns the end record when the job just ended, else None."""
        with self.lock:
            job = self.job
            if job is None:
                return None
            t = self.now()
            was_silent = self._track(st, t)
            if st is None or st.get("error_msg"):
                job.record({"error_msg": (st or {}).get("error_msg", NO_PORT)})
                # tell once after 2 minutes, then remind every 30 (not every 2: a long print could ping all night)
                if t - self.silent_since > 120 and (self.silent_alerted is None or t - self.silent_alerted > 1800):
                    first = self.silent_alerted is None
                    self.silent_alerted = t
                    alert("Printer not answering" if first else "Printer still not answering",
                          "%s: no answer over USB for %d min. The print runs from the printer's memory and should "
                          "carry on. DON'T switch the printer off: that ends the print."
                          % (job.info["name"], (t - self.silent_since) // 60))
                return None
            if self.silent_alerted is not None:
                self.silent_alerted = None
                alert("Printer answering again", "%s: the Mac can see the printer again (it was silent %d min)."
                      % (job.info["name"], (t - was_silent) // 60))
            blind = was_silent is not None and t - was_silent > BLIND_S
            job.record(st)
            code, pct = st.get("state_code"), st.get("progress_pct")
            err = st.get("error") or "0"
            if self.errors_at_start is None:
                self.errors_at_start = err
            if code in PRINTING:
                self.seen_printing = True

            # progress first, also when this status carries an error: after a blind spell (USB unplugged) it is the only
            # one that says how far the print got. 12/12: a jam at 62% was saved as layer 18 (3.7 mm) from the last
            # reading before the cable came out, on a part 51 mm tall; resuming there would have crashed the nozzle.
            # (Ignore the jump to 100 a stuck printer makes before it ends.)
            moved = False
            if code in PRINTING and pct is not None and (
                    self.last_pct is None or (pct > self.last_pct and not (pct == 100 and self.last_pct < 95))):
                moved = True
                self.last_change = t
                self.last_pct = pct
                # the percent is a whole number (74 means 74.0-74.99): take the latest layer it could be on,
                # since resuming one layer high (a 0.2 mm gap) is safer than one low (nozzle into plastic)
                self.position = layer_at(job.info["layers"], pct + 0.99) or self.position

            # an error the printer reports, or a fatal state: stopped
            if err not in ("0", self.errors_at_start) or code in FATAL:
                from .printer import describe_errors, error_advice
                reason = "; ".join(describe_errors(err)) or st.get("state", "fatal error")
                if not self.seen_printing:      # nothing on the bed: no layer to resume from
                    return self._end("not started", "Printer error: " + reason, error_advice(err))
                return self._end("stopped", "Printer error: " + reason, error_advice(err))

            if code in PRINTING and pct is not None:
                if not moved and pct == self.last_pct and t - self.last_change > self._stall_limit_s():
                    return self._end("stopped", "Stalled: the printer says printing but has been stuck at %d%% for "
                                     "%d minutes" % (pct, (t - self.last_change) // 60),
                                     "Switch the printer off and on, then resume from the saved layer.")

            if code == IDLE and not self.seen_printing and t - self.started_at > 120:
                return self._end("not started", "The printer went back to idle without printing", "Send it again.")

            # the job ended
            if self.seen_printing and (code in ENDED + CANCELLED or code == IDLE):
                if self.user_cancelled and code in CANCELLED + (IDLE,):
                    return self._end("cancelled")
                if ((self.last_pct or 0) >= self._done_pct() or self.heater_off) and code != 9602:
                    return self._end("finished")
                if code == 9509 and self.idle_since is not None:
                    return self._end("finished")
                if blind and code not in CANCELLED and self._ran_to_the_end(code, t):
                    return self._end("finished", "The Mac couldn't see the printer at the end (USB silent %d min), but "
                                     "the printer had the time it needed" % ((t - was_silent) // 60), at=self.eta)
                if code == IDLE:
                    if self.idle_since is None:
                        self.idle_since, self.idle_after = t, (was_silent, blind)
                    if t - self.idle_since < IDLE_WAIT_S:
                        return None
                    was_silent, blind = self.idle_after     # the silence before it came back idle, not since
                if blind:
                    # we didn't see how it ended: it may have finished, or been cancelled or switched off
                    return self._end("unseen", "The print ended while the printer wasn't answering over USB "
                                     "(silent %d min)" % (((self.idle_since or t) - was_silent) // 60),
                                     "Check the part. If it's complete, press ✓ on it in Up next.")
                if code == IDLE and was_silent:
                    why = "The printer was switched off or restarted during the print"
                else:
                    why = "The printer ended the print early (at %s%%)" % self.last_pct
                return self._end("stopped", why, "Check the part, then resume from the saved layer.")
            return None

    def view(self):
        """What the app shows: the job, and where it is now."""
        with self.lock:
            if self.job is None:
                return None
            v = self.job.summary()
            v["position"] = self.position
            v["last_pct"] = self.last_pct
            return v


def stopped_job():
    """The most recent job, if it stopped (so it can be resumed)."""
    j = Job.latest()
    return j if j and (j.info.get("end") or {}).get("kind") == "stopped" else None


def dismiss(job):
    job.info["end"]["dismissed"] = True
    job.save()

