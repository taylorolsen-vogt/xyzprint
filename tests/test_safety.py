"""Tests for the safety net: layer table, the watcher (replaying the 12/10 freeze), resume files, error words.
Run: python3 -m unittest discover -s tests -v   (from ~/xyzprint)
"""
import json
import os
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from xyzprint import jobs  # noqa: E402
from xyzprint.printer import describe_errors, error_advice  # noqa: E402
from xyzprint.resume import resume_gcode  # noqa: E402


def part(layers=10, per_layer=10.0):
    """A small sliced-looking part: each layer feeds per_layer mm (net), un-retracting at the start and
    retracting at the end the way PrusaSlicer does."""
    out = ["; test part", "M104 S205", "G28", "G92 E0"]
    for n in range(layers):
        z = 0.3 + 0.2 * n
        out += [";LAYER_CHANGE", ";Z:%.1f" % z, ";HEIGHT:0.2", "G92 E0", "G1 Z%.1f" % z,
                "G1 X70 Y20 F3000", "G1 E1 F1800", "G1 X80 Y20 E%.3f" % (1 + per_layer / 2),
                "G1 X80 Y130 E%.3f" % (1 + per_layer), "G1 E%.3f F1800" % per_layer]   # retract 1 mm
    return "\n".join(out) + "\n"


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class Safety(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self._saved = (jobs.JOBS, jobs.CURRENT, jobs.alert)
        jobs.JOBS, jobs.CURRENT = self.tmp, os.path.join(self.tmp, "current.json")
        self.alerts = []
        jobs.alert = lambda title, text: self.alerts.append((title, text))
        self.clock = Clock()

    def tearDown(self):
        jobs.JOBS, jobs.CURRENT, jobs.alert = self._saved

    def watch(self, gcode=None):
        job = jobs.Job.create("rail.stl", gcode or part(), model="/models/rail.stl")
        w = jobs.Watch(job, now=self.clock)
        return w, job

    def feed(self, w, code, pct, err="0", dt=15):
        self.clock.t += dt
        return w.update({"state_code": code, "state": "x", "progress_pct": pct, "error": err})

    def test_layer_table_is_net_filament_over_header_total(self):
        t = jobs.layer_table(part(10))
        self.assertEqual([r["layer"] for r in t], list(range(1, 11)))
        self.assertEqual(t[0]["pct"], 0)
        self.assertAlmostEqual(t[5]["pct"], 50, delta=1)
        # a header total twice the file's filament (a resumed file keeps the whole part's total) halves the percents
        t2 = jobs.layer_table(part(10) + "; filament used [mm] = 200\n")
        self.assertAlmostEqual(t2[5]["pct"], 25, delta=1)
        self.assertEqual(jobs.layer_at(t, 52)["layer"], 6)
        self.assertEqual(jobs.layer_table(part(3), first_layer=21)[0]["layer"], 21)

    def test_the_12_10_freeze(self):
        """Stuck at 74% with a cartridge chip error, then a fake 100%, finishing, cancelling."""
        w, job = self.watch()
        for pct in (0, 10, 30, 50, 70, 74):
            self.assertIsNone(self.feed(w, 9505, pct))
        end = self.feed(w, 9505, 74, err="1073742344")
        self.assertEqual(end["kind"], "stopped")
        self.assertEqual(end["layer"], 8)                 # 74% of a 10-layer part: layer 8 had started
        self.assertIn("cartridge chip", end["reason"])
        self.assertIn("Reseat the cartridge", end["advice"])
        self.assertEqual(len(self.alerts), 1)
        self.assertEqual(jobs.stopped_job().info["end"]["layer"], 8)
        self.assertIsNone(jobs.Job.current())
        # what came after changes nothing
        self.assertIsNone(self.feed(w, 9505, 100, err="1073742344"))
        self.assertIsNone(self.feed(w, 9602, 0))

    def test_stall_without_error(self):
        w, _ = self.watch()
        for pct in range(0, 41, 2):
            self.feed(w, 9505, pct, dt=30)               # 1% every 15 s
        end = None
        for _ in range(30):
            end = end or self.feed(w, 9505, 40, dt=15)
        self.assertEqual(end["kind"], "stopped")
        self.assertIn("Stalled", end["reason"])
        self.assertEqual(end["layer"], 5)

    def test_no_false_stall_on_a_slow_print(self):
        w, _ = self.watch()
        for pct in range(0, 20):
            self.assertIsNone(self.feed(w, 9505, pct, dt=600))   # 10 min per percent
        self.assertIsNone(self.feed(w, 9505, 19, dt=1200))       # 20 more minutes on the same percent: fine

    def test_finished(self):
        w, _ = self.watch()
        for pct in (0, 50, 98, 100):
            self.feed(w, 9505, pct)
        end = self.feed(w, 9509, 100)
        self.assertEqual(end["kind"], "finished")
        self.assertEqual(end["model"], "/models/rail.stl")      # so it can move to History
        self.assertIsNone(jobs.stopped_job())

    def test_user_cancel_is_not_an_alarm(self):
        w, _ = self.watch()
        self.feed(w, 9505, 20)
        w.cancelled_by_user()
        end = self.feed(w, 9602, 0)
        self.assertEqual(end["kind"], "cancelled")
        self.assertEqual(self.alerts, [])

    def test_power_cycle_mid_print(self):
        w, _ = self.watch()
        self.feed(w, 9505, 30)
        self.clock.t += 60
        w.update(None)
        self.assertIsNone(self.feed(w, 9511, None))           # finished prints pass through idle too: wait a minute
        end = self.feed(w, 9511, None, dt=61)
        self.assertEqual(end["kind"], "stopped")

    def test_the_12_12_small_print(self):
        """test_F: the percent went 0, 36, 73, then the heater off, two silent polls, idle. It had finished."""
        w, _ = self.watch()
        def st(code, pct, target, err="0"):
            self.clock.t += 5
            return w.update({"state_code": code, "state": "x", "progress_pct": pct, "error": err,
                             "nozzle_target_c": target})
        for pct in (0, 36, 73):
            self.assertIsNone(st(9505, pct, 210))
        self.assertIsNone(st(9505, 73, 0))
        w.update(None)
        self.assertEqual(st(9511, 0, 0)["kind"], "finished")

    def test_a_jam_cuts_the_heater_but_is_not_finished(self):
        w, _ = self.watch()
        for pct, target, err in ((0, 210, "0"), (76, 210, "0"), (76, 0, "1073742339")):
            self.clock.t += 5
            end = w.update({"state_code": 9505, "state": "x", "progress_pct": pct, "error": err,
                            "nozzle_target_c": target})
        self.assertEqual(end["kind"], "stopped")

    def test_the_12_12_jam_while_unplugged(self):
        """USB unplugged at 30%, jam at 62%, plugged back in: the resume layer comes from the jam's own percent."""
        for restart in (False, True):       # the app left open, or closed and opened again
            w, job = self.watch()
            for pct in (0, 20, 30):
                self.assertIsNone(self.feed(w, 9505, pct))
            self.clock.t += 3 * 3600
            if restart:
                w = jobs.Watch(jobs.Job(job.folder), now=self.clock)
            end = self.feed(w, 9505, 62, err="1073742339")
            self.assertEqual((end["kind"], end["pct"], end["layer"]), ("stopped", 62, 7))

    def test_idle_then_bed_not_cleared_is_finished(self):
        w, _ = self.watch()
        self.feed(w, 9505, 36)
        self.assertIsNone(self.feed(w, 9511, 0))
        self.assertEqual(self.feed(w, 9509, 0)["kind"], "finished")

    def test_usb_silence_alerts_once_then_every_30_min(self):
        # 12/11: the printer stopped answering over USB mid-print and the old watcher pinged every 2 minutes
        w, _ = self.watch()
        self.feed(w, 9505, 14)
        for _ in range(60):                   # an hour without an answer, polled every minute
            self.clock.t += 60
            w.update(None)
        titles = [a[0] for a in self.alerts]
        self.assertEqual(titles[0], "Printer not answering")
        self.assertLessEqual(len(titles), 3)
        self.assertIn("DON'T switch the printer off", self.alerts[0][1])
        self.feed(w, 9505, 30)
        self.assertEqual(self.alerts[-1][0], "Printer answering again")

    def test_end_unseen_after_long_silence_is_not_a_resume(self):
        w, _ = self.watch()
        self.feed(w, 9505, 14)
        self.clock.t += 8
        w.update(None)
        self.clock.t += 3600
        w.update(None)
        end = self.feed(w, 9509, 0)
        self.assertEqual(end["kind"], "unseen")
        self.assertIsNone(jobs.stopped_job())      # no Resume banner at a layer we know is out of date
        self.assertEqual(self.alerts[-1][0], "Print ended: check it")

    def quiet_print(self, rows):
        """A watcher started over a black box with these rows: [(clock time, status)], as after an app restart."""
        job = jobs.Job.create("m.stl", part(), model="/models/m.stl", error_before="0")
        with open(os.path.join(job.folder, "status.jsonl"), "w") as f:
            for t, st in rows:
                f.write(json.dumps(dict(st, t=time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(t)))) + "\n")
        return jobs.Watch(jobs.Job(job.folder), now=self.clock)

    T0 = 1.8e9
    GOING = {"state_code": 9505, "progress_pct": 14, "remaining_min": 471, "error": "0"}
    SILENT = {"error_msg": "no status from the printer on /dev/cu.usbmodem101"}
    GONE = {"error_msg": "no answer"}

    def test_the_12_11_print_that_finished_unseen(self):
        """USB silent at 14%, printer switched off after it had finished, Mac restarted, printer back on idle."""
        h = 3600
        silent = [(self.T0 + 8 + i * 300, self.SILENT) for i in range(96)]           # 7.9 h, past the 471 min
        w = self.quiet_print([(self.T0, self.GOING)] + silent + [(self.T0 + 8 * h, self.GONE)])
        self.clock.t = self.T0 + 22 * h
        end = self.feed(w, 9511, 0)
        self.assertEqual(end["kind"], "finished")             # so it moves to History
        self.assertEqual(end["model"], "/models/m.stl")
        self.assertEqual(end["at"], time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(self.T0 + 471 * 60)))
        self.assertIsNone(jobs.stopped_job())

    def test_switched_off_before_it_could_finish_is_not_finished(self):
        h = 3600
        rows = [(self.T0 + i * 300, self.SILENT) for i in range(1, 24)]
        w = self.quiet_print([(self.T0, self.GOING)] + rows + [(self.T0 + 2 * h, self.GONE)])
        self.clock.t = self.T0 + 22 * h
        self.assertIsNone(self.feed(w, 9511, 0))
        self.assertEqual(self.feed(w, 9511, 0, dt=61)["kind"], "unseen")

    def test_app_closed_during_the_print(self):
        h = 3600
        w = self.quiet_print([(self.T0, self.GOING)])
        self.clock.t = self.T0 + 22 * h
        self.assertEqual(self.feed(w, 9509, 100)["kind"], "finished")    # the printer still says finished
        w = self.quiet_print([(self.T0, self.GOING)])
        self.clock.t = self.T0 + 22 * h
        self.assertIsNone(self.feed(w, 9511, 0))
        end = self.feed(w, 9511, 0, dt=61)
        self.assertEqual(end["kind"], "unseen")                          # idle: no telling when it went off
        self.assertIn("silent 1320 min", end["reason"])
        w = self.quiet_print([(self.T0, self.GOING)])
        self.clock.t = self.T0 + 22 * h
        self.assertEqual(self.feed(w, 9602, 0)["kind"], "unseen")        # cancelled is never finished

    def test_print_refused_at_the_start(self):
        # 12/12: the chip's count was at zero, and the printer sat in "starting" with the error from the first status
        job = jobs.Job.create("m.stl", part(), model="/models/m.stl", error_before="0")
        w = jobs.Watch(job, now=self.clock)
        end = self.feed(w, 9500, 0, err="1073742343")
        self.assertEqual(end["kind"], "not started")
        self.assertIn("DID NOT START", self.alerts[0][0])
        self.assertIsNone(jobs.stopped_job())                 # nothing on the bed to resume

    def test_back_to_idle_without_printing(self):
        w, _ = self.watch()
        self.assertIsNone(self.feed(w, 9511, 0))              # just uploaded: give it a moment
        self.assertEqual(self.feed(w, 9511, 0, dt=200)["kind"], "not started")

    def test_server_restart_mid_print_keeps_the_job(self):
        w, job = self.watch()
        for pct in (0, 10, 40):
            self.feed(w, 9505, pct)
        w2 = jobs.Watch(jobs.Job(job.folder), now=self.clock)     # the server restarted
        self.assertTrue(w2.seen_printing)
        self.assertEqual(w2.last_pct, 40)
        for pct in (60, 98):
            self.feed(w2, 9505, pct)
        self.assertEqual(self.feed(w2, 9509, 100)["kind"], "finished")

    def test_resume_file_keeps_layer_numbers(self):
        src = part(10)
        text, info = resume_gcode(src, 6)
        self.assertEqual(info["layer"], 6)
        self.assertAlmostEqual(info["z"], 1.3)
        head = text.split(";LAYER_CHANGE")[0]
        self.assertLess(head.index("G28 X0 Y0"), head.index("G28 Z0"))
        self.assertIn("G1 Z6.30", head)                  # up above the part before moving over it
        self.assertEqual(jobs.layer_table(text, 6)[0]["layer"], 6)
        self.assertEqual(text.count(";LAYER_CHANGE"), 5)

    def test_resumed_print_finishes_at_its_own_end_percent(self):
        # 12/10: the 02_pan_r resume (layers 21-24) ended at 25%, because the header still carries the whole part's
        # filament; the printer then went quiet and came back idle. That's a finished print, not a stopped one.
        src = part(10) + "; filament used [mm] = 100.0\n"   # PrusaSlicer writes it at the end
        text, _ = resume_gcode(src, 8)
        self.assertAlmostEqual(jobs.end_pct(text), 33, delta=1)   # 3 layers of 10 mm + the 3 mm prime, of 100
        job = jobs.Job.create("rail.from-layer-8.gcode", text, src, 8, model="/models/rail.stl")
        w = jobs.Watch(job, now=self.clock)
        for pct in (0, 10, 20, 31):     # ends at 33: the last percent shown can fall a little short
            self.feed(w, 9505, pct)
        self.clock.t += 20
        w.update(None)
        end = self.feed(w, 9511, 0)
        self.assertEqual(end["kind"], "finished")
        self.assertEqual(end["model"], "/models/rail.stl")

    def test_resumed_print_stopping_early_is_still_stopped(self):
        src = part(10) + "; filament used [mm] = 100.0\n"   # PrusaSlicer writes it at the end
        text, _ = resume_gcode(src, 8)
        w = jobs.Watch(jobs.Job.create("r.gcode", text, src, 8), now=self.clock)
        self.feed(w, 9505, 0)
        self.feed(w, 9505, 10)
        self.assertIsNone(self.feed(w, 9511, 0))
        end = self.feed(w, 9511, 0, dt=61)
        self.assertEqual(end["kind"], "stopped")

    def test_resume_heats_to_the_files_temperature(self):
        text, _ = resume_gcode(part(6).replace("M104 S205", "M104 S210"), 3)
        head = text.split(";LAYER_CHANGE")[0]
        self.assertIn("M109 S210", head)

    def test_resume_refuses_a_part_in_the_home_corner(self):
        with self.assertRaises(ValueError):
            resume_gcode(part(4).replace("X70 Y20", "X2 Y2").replace("X80 Y20", "X5 Y5"), 2)

    def test_error_words(self):
        self.assertEqual(describe_errors("1073742344"), ["cartridge chip can't be written (0007)"])
        self.assertEqual(describe_errors("536871432"), ["cartridge chip can't be written (0007)"])
        self.assertEqual(describe_errors("0"), [])
        self.assertIn("off and on", error_advice("12345"))


if __name__ == "__main__":
    unittest.main()
