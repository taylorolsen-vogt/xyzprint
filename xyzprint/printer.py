"""Talk to an XYZprinting da Vinci printer over USB (the 'v3' serial protocol: mini w / w+, miniMaker, nano, Jr.).

Protocol as documented by miniMover (reality-boy/miniMover, MIT):
  - 115200 baud, 8N1. Commands are plain text with no line ending, e.g. "XYZv3/query=a".
  - A status query answers with "key:value" lines and ends with a line "$".
  - Actions answer "ok" (or "E<code>" on error).
  - Printing: "XYZv3/upload=temp.gcode,<size>\n" -> ok, then the .3w file in blocks of the printer's packet size
    (query 'o:p8' = 8 KB): [block number][block length][data][0], all words big-endian, each answered "ok";
    then "XYZv3/uploadDidFinish" -> ok. The printer then prints on its own; the Mac can disconnect.
Uses only the Python standard library (termios), so nothing has to be installed.
"""
import glob
import os
import select
import struct
import termios
import time

STATES = {
    9500: "starting", 9501: "heating", 9502: "printing", 9503: "calibrating", 9504: "calibration done",
    9505: "printing", 9506: "cooling done", 9507: "cooling", 9508: "finishing", 9509: "finished (bed not cleared yet)",
    9510: "job done (clear the bed)", 9511: "idle", 9512: "stopped", 9513: "loading filament",
    9514: "unloading filament", 9515: "auto-calibrating", 9516: "jog mode", 9517: "fatal error",
    9520: "checking file", 9530: "loading filament", 9531: "unloading filament", 9532: "jog mode",
    9533: "fatal error", 9534: "homing", 9535: "calibrating", 9536: "cleaning nozzle", 9537: "reading SD file",
    9538: "printing SD file", 9540: "adjusting z offset", 9601: "paused", 9602: "cancelling", 9700: "busy",
}


# The status line "e:" holds error numbers like 1073742344 (0x40000208); the low 16 bits name the error.
# Meanings from miniMover's notes (the 4-digit number is the code XYZ's manuals use). The ones for parts a
# mini w+ doesn't have (heated bed, doors, scanner) are left out and show as a number.
# code: (what it means, what to do)
OFF_ON = "Switch the printer off and on, then resume from the saved layer."
ERRORS = {
    0x001B: ("printer busy", "Wait for it to finish what it is doing."),
    0x0101: ("nozzle can't reach its temperature (0011)", "Switch off; check the nozzle heater cable. " + OFF_ON),
    0x0103: ("nozzle temperature out of control (0014)", "Switch off; check the nozzle heater cable. " + OFF_ON),
    0x0105: ("internal storage error (0040)", OFF_ON),
    0x0108: ("X axis can't move or its endstop is bad (0030)", "Check nothing blocks the head. " + OFF_ON),
    0x0109: ("Y axis can't move or its endstop is bad (0031)", "Check nothing blocks the bed. " + OFF_ON),
    0x010A: ("Z axis can't move or its endstop is bad (0032)", "Check nothing blocks the Z axis. " + OFF_ON),
    0x010B: ("memory error (0050)", OFF_ON),
    0x010D: ("internal communication error (0051)", OFF_ON),
    0x010E: ("extruder storage error (0052)", "Reseat the extruder's cable. " + OFF_ON),
    0x010F: ("nozzle not recognised (0054)", "Reseat the nozzle. " + OFF_ON),
    0x0201: ("connection error between computer and printer (0201)", "Check the USB cable. " + OFF_ON),
    0x0202: ("firmware update error", "Switch the printer off and on."),
    0x0203: ("filament jam", "Clear the jam (unload, cut the end, load), then resume from the saved layer."),
    0x0205: ("wrong filament", "The cartridge chip reports a filament this printer won't use."),
    0x0206: ("no cartridge (0028)", "Seat the cartridge. " + OFF_ON),
    0x0207: ("cartridge empty by its chip (0029)", "The chip's count ran out; the filament itself may not have."),
    0x0208: ("cartridge chip can't be written (0007)", "Reseat the cartridge. " + OFF_ON),
    0x0209: ("cartridge chip can't be read (0008)", "Reseat the cartridge. " + OFF_ON),
    0x020C: ("internal storage error (0040)", OFF_ON),
    0x020D: ("file version not supported", "Re-slice and send the file again."),
    0x020F: ("no filament installed", "Load filament, then resume from the saved layer."),
    0x0403: ("filament low (by the chip)", "Nothing to do yet."),
    0x0404: ("filament low or out (by the chip)", "Check the filament, then resume from the saved layer."),
    0x0405: ("filament out (by the chip)", "Check the filament, then resume from the saved layer."),
}


def _codes(field):
    for part in str(field).split(","):
        part = part.strip()
        if part.isdigit() and int(part):
            yield int(part) & 0xFFFF


def describe_errors(field):
    """'1073742344' or '1073742342,1073742345' -> list of plain-language errors ([] when none)."""
    return [ERRORS[c][0] if c in ERRORS else "printer error 0x%04X" % c for c in _codes(field)]


def error_advice(field):
    """What to do about the errors in the field (one line)."""
    tips = []
    for c in _codes(field):
        tip = ERRORS[c][1] if c in ERRORS else OFF_ON
        if tip not in tips:
            tips.append(tip)
    return " ".join(tips) or OFF_ON

# states the printer passes through on its own after a job; a new upload has to wait for them to end
WINDING_DOWN = (9506, 9507, 9508, 9602)


def find_ports():
    """USB serial ports that could be the printer (macOS names them /dev/cu.usbmodem*)."""
    return sorted(glob.glob("/dev/cu.usbmodem*") + glob.glob("/dev/cu.usbserial*"))


class PrinterError(Exception):
    pass


class Printer:
    def __init__(self, port=None, timeout=5.0, log=None):
        ports = [port] if port else find_ports()
        if not ports:
            raise PrinterError("No printer found on USB. Plug it in and switch it on (it shows up as /dev/cu.usbmodem…).")
        self.port, self.timeout, self.log = ports[0], timeout, log or (lambda s: None)
        self.fd = os.open(self.port, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
        a = termios.tcgetattr(self.fd)
        a[0] = 0                                                            # iflag: raw
        a[1] = 0                                                            # oflag: raw
        a[2] = termios.CS8 | termios.CREAD | termios.CLOCAL                 # 8N1
        a[3] = 0                                                            # lflag: raw, no echo
        a[4] = a[5] = termios.B115200
        a[6][termios.VMIN], a[6][termios.VTIME] = 0, 0
        termios.tcsetattr(self.fd, termios.TCSANOW, a)
        termios.tcflush(self.fd, termios.TCIOFLUSH)
        self._buf = b""

    def close(self):
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()

    # ── low level ──
    def _write(self, data):
        if isinstance(data, str):
            data = data.encode()
        view = memoryview(data)
        while view:
            _, w, _ = select.select([], [self.fd], [], self.timeout)
            if not w:
                raise PrinterError("USB write timed out")
            n = os.write(self.fd, view)
            view = view[n:]

    def _readline(self, timeout=None):
        end = time.time() + (self.timeout if timeout is None else timeout)
        while b"\n" not in self._buf:
            left = end - time.time()
            if left <= 0:
                return None
            r, _, _ = select.select([self.fd], [], [], left)
            if r:
                chunk = os.read(self.fd, 4096)
                if chunk:
                    self._buf += chunk
        line, self._buf = self._buf.split(b"\n", 1)
        return line.decode(errors="replace").strip()

    def _drain(self, wait=0.05):
        time.sleep(wait)
        while True:
            r, _, _ = select.select([self.fd], [], [], 0)
            if not r or not os.read(self.fd, 4096):
                break
        self._buf = b""

    def _expect_ok(self, timeout=None):
        end = time.time() + (self.timeout if timeout is None else timeout)
        while time.time() < end:
            line = self._readline(max(0.05, end - time.time()))
            if line is None:
                break
            if line == "ok":
                self._drain(0.02)
                return True
            if line.startswith("E"):
                raise PrinterError("the printer refused the command (" + line + ")")
            if line in ("", "$"):
                continue
            self.log("printer: " + line)
        raise PrinterError("printer did not answer ok")

    # ── commands ──
    def query(self, what="a"):
        """Status as a dict of the printer's one-letter fields, plus friendly keys."""
        self._drain()
        self._write("XYZv3/query=" + what)
        raw, end = {}, time.time() + self.timeout
        while time.time() < end:
            line = self._readline(max(0.05, end - time.time()))
            if line is None or line == "$":
                break
            if len(line) > 1 and line[1] == ":":
                raw[line[0]] = line[2:]
        if not raw:
            raise PrinterError("no status from the printer on " + self.port)
        return self._interpret(raw)

    @staticmethod
    def _interpret(raw):
        s = {"raw": raw}
        if "p" in raw:
            s["model"] = raw["p"]
        if "n" in raw:
            s["name"] = raw["n"].strip()
        if "v" in raw:
            s["firmware"] = raw["v"]
        if "i" in raw:
            s["serial"] = raw["i"]
        if "j" in raw:
            code = int(raw["j"].split(",")[0])
            s["state_code"], s["state"] = code, STATES.get(code, "state %d" % code)
        if "t" in raw:                      # t:count,temp[,target]
            p = raw["t"].split(",")
            if len(p) >= 2:
                s["nozzle_c"] = int(p[1])
            if len(p) >= 3:
                s["nozzle_target_c"] = int(p[2])
        if "d" in raw:                      # d:percent,elapsed_min,remaining_min
            p = [int(x) for x in raw["d"].split(",") if x.strip().lstrip("-").isdigit()]
            if len(p) == 3:
                s["progress_pct"], s["elapsed_min"], s["remaining_min"] = p
        if "f" in raw:                      # f:count,remaining_mm
            p = raw["f"].split(",")
            if len(p) >= 2 and p[1].lstrip("-").isdigit():
                s["filament_left_m"] = round(int(p[1]) / 1000.0, 1) if int(p[1]) >= 0 else None
        if "e" in raw:
            s["error"] = raw["e"]
            s["errors"] = describe_errors(raw["e"])
        if "o" in raw:                      # o:p8,t1,c1,a+  (p = packet size in KB)
            for part in raw["o"].split(","):
                if part[:1] == "p" and part[1:].isdigit():
                    s["packet_bytes"] = int(part[1:]) * 1024
        return s

    def action(self, cmd, timeout=None):
        """Send one XYZv3 command that answers 'ok'."""
        self._drain()
        self._write(cmd)
        return self._expect_ok(timeout)

    def upload_and_print(self, data, progress=None):
        """Send a .3w file (bytes) and start printing it."""
        st = self.query()
        # still winding down the last job (cancelling takes a few minutes): wait for it instead of refusing
        end = time.time() + 600
        while st.get("state_code") in WINDING_DOWN and time.time() < end:
            self.log("waiting for the printer to finish %s" % st.get("state"))
            time.sleep(5)
            st = self.query()
        if st.get("state_code") in (9509, 9510):
            # the last job is over and the printer waits to be told the bed was cleared; the user confirmed it is
            self.log("telling the printer the bed is clear")
            self.bed_cleared()
            for _ in range(20):
                time.sleep(0.5)
                st = self.query()
                if st.get("state_code") == 9511:
                    break
        if st.get("state_code") not in (9511, None):
            raise PrinterError("printer is busy: " + st.get("state", "?"))
        block = st.get("packet_bytes", 8192)
        self._drain()
        self._write("XYZv3/upload=temp.gcode,%d\n" % len(data))
        self._expect_ok(10)
        n = (len(data) + block - 1) // block
        for i in range(n):
            chunk = data[i * block:(i + 1) * block]
            self._write(struct.pack(">II", i, len(chunk)) + chunk + struct.pack(">I", 0))
            self._expect_ok(10)
            if progress:
                progress((i + 1) / n)
        self._write("XYZv3/uploadDidFinish")
        self._expect_ok(10)

    def update_firmware(self, data, progress=None):
        """Install an XYZ firmware file (16-byte label like dv1MW0C000+3.2.7, then the encrypted image), the way XYZ's
        own one-click updater for the mini w+ does: the same numbered blocks as a print. Refuses a file made for
        another model, and a printer that isn't idle. A failed block stops it: nothing is retried."""
        label = data[:16].decode("ascii", "replace")
        model = label.split("+")[0]
        st = self.query()
        if "+" not in label or model != st.get("model"):
            raise PrinterError("this firmware is for '%s', and the printer is '%s': not sent" % (label, st.get("model")))
        if st.get("state_code") != 9511 or (st.get("error") or "0") != "0":
            raise PrinterError("the printer must be idle with no error (it is '%s'): switch it off and on first"
                               % st.get("state"))
        block, body = 8192, data[16:]
        n = (len(body) + block - 1) // block
        self._drain()
        self._write("XYZv3/firmware=temp.bin,%d\n" % len(body))
        self._expect_ok(60)
        for i in range(n):
            chunk = body[i * block:(i + 1) * block]
            self._write(struct.pack(">II", i, len(chunk)) + chunk + struct.pack(">I", 0))
            try:
                self._expect_ok(30)
            except PrinterError as e:
                raise PrinterError("stopped at block %d of %d: %s" % (i + 1, n, e))
            if progress:
                progress((i + 1) / n)
        time.sleep(0.5)
        self._write("XYZv3/uploadDidFinish")

    def cancel(self):
        return self.action("XYZv3/config=print[cancel]")

    def pause(self):
        return self.action("XYZv3/config=print[pause]")

    def resume(self):
        return self.action("XYZv3/config=print[resume]")

    def bed_cleared(self):
        """Tell the printer the finished print was taken off the bed."""
        return self.action("XYZv3/config=print[complete]")

    def home(self):
        return self.action("XYZv3/action=home", timeout=30)

    def _start_stat(self, cmd, prefix, timeout=10):
        """Filament load/unload answer with progress lines like load:{"stat":"start"} instead of 'ok'."""
        self._drain()
        self._write(cmd)
        end = time.time() + timeout
        while time.time() < end:
            line = self._readline(max(0.05, end - time.time()))
            if line is None:
                break
            if line == "ok" or (line.startswith(prefix + ":") and '"start"' in line):
                self.log("printer: " + line)
                return True
            if line.startswith(prefix + ":") and '"fail"' in line:
                raise PrinterError("printer refused: " + line)
            if line.startswith("E"):
                raise PrinterError("the printer refused the command (" + line + ")")
        raise PrinterError("printer did not start " + prefix)

    # Loading: the printer heats the nozzle, then feeds filament until told to stop (load_done), or stops by itself
    # after a few minutes. The mini w+ has no button for this, so the app sends it.
    def load_filament(self):
        return self._start_stat("XYZv3/action=load:new", "load")

    def load_done(self):
        self._drain()
        self._write("XYZv3/action=load:cancel")
        return True

    def unload_filament(self):
        return self._start_stat("XYZv3/action=unload:new", "unload")

    def unload_done(self):
        self._drain()
        self._write("XYZv3/action=unload:cancel")
        return True
