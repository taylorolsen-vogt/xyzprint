# xyzprint

Keep using an **XYZprinting da Vinci mini w+** after XYZprinting's software went away.

XYZprinting's website and downloads are gone, and the printer only accepts its own encrypted `.3w` print files
over its own USB protocol. xyzprint replaces XYZware / XYZprint on a Mac:

- **A Mac app** with a model view like XYZware's: the 150 mm build volume in 3D, your model on the plate, rotate in
  90° steps, scale, a fit check, and a **Preview** tab that shows the sliced toolpaths layer by layer with the print
  time and filament estimate.
- **Slicing** with PrusaSlicer's command line and a profile for the mini w+ (PLA, 0.4 mm nozzle, no heated bed).
- **`.3w` files**: G-code in, encrypted `.3w` out (and back, for checking).
- **USB printing**: status, upload and print, pause / resume / cancel, home, filament load and unload.

Tested on a da Vinci **mini w+** (firmware 1.2.6) on macOS (Apple Silicon). Other XYZ printers that use the same
"v3" USB protocol (mini w, miniMaker, nano, Jr. line) may work with a different profile and model number, but are untested.

![icon](desktop/icon-1024.png)

## Install

```sh
git clone https://github.com/taylorolsen-vogt/xyzprint.git ~/xyzprint
brew install --cask prusaslicer        # the slicer (only needed for .stl files)
~/xyzprint/desktop/build.sh            # builds ~/Applications/xyzprint.app
```

Python 3 (the one that ships with macOS is fine) and macOS's built-in `openssl` are all it needs otherwise:
nothing else to install.

The app lists models from `~/xyzprint/models` (created on first run). To use another folder, put
`{"folder": "~/path/to/models"}` in `~/xyzprint/config.json`, or set `XYZPRINT_FOLDER`. You can also open or drag
any `.stl`, `.gcode` or `.3w` into the app.

## Use

Plug the printer in by USB and switch it on; the **Printer** panel shows its state, nozzle temperature and filament.

1. **Load filament**: press *Load filament*. The printer heats the nozzle, then feeds. Push the filament by hand
   through the guide tube until the extruder gears catch it; when plastic comes out of the nozzle, press *Done*.
2. Pick a model, check it fits, press **Slice** to see the toolpaths and the estimate, then **Print**.
   The printer prints on its own once the upload finishes; the Mac can disconnect.
3. When a print is done the printer waits for *Bed cleared* (pressing *Print* again sends it for you).

Use glue stick on the bed (as XYZprinting recommended): without it PLA did not stick well on our printer.

Print a small test first: `calibration/test_F.stl` is a flat "F" (about 7 minutes) that shows whether the
first layer sticks and how prints are oriented on the bed.

Command line:

```sh
cd ~/xyzprint
python3 -m xyzprint status                       # printer state
python3 -m xyzprint print part.stl --brim 8      # slice, convert, upload, print
python3 -m xyzprint convert part.gcode           # -> part.3w, no printer needed
python3 -m xyzprint decode part.3w               # -> G-code, to check a file
python3 -m xyzprint ui                           # the app's page in a browser: http://127.0.0.1:8772
python3 -m unittest discover -s tests -v         # tests (include a fake printer on a virtual serial port)
```

## Up next and history

The left panel lists **Up next**: the models still to print. When the safety net sees a print finish, that model
moves to **History** (newest first, with the date). If the printer stops answering over USB before the end, the app
goes by the printer's own time left: if it stayed on at least that long, the print counts as finished. Hover a row: ✓ moves it to History by hand (for something
printed some other way), ↺ puts a History entry back in Up next, ✕ deletes it from the list. Deleting never touches
the model files in your print folder; imported copies (`~/xyzprint/imports`) go to the Trash. The lists are kept in
`~/xyzprint/library.json`.

## Safety net

Every print gets a black box in `~/xyzprint/jobs/`: the G-code that was sent and the printer's status every few
seconds. While the app is open (window or not) it watches the print and shows roughly which layer it is on. If the
print stops (a printer error, a stall where the percent stops moving, the printer ending the job early, or a power
cut) it saves the layer it got to and tells you what happened and what to do, with a Mac notification. Add
`"alert_imessage": "<your phone number or Apple ID>"` to `~/xyzprint/config.json` to get the alert as an iMessage too.

Then **Resume from layer** finishes the part where it is on the bed: the printer homes at the edge, away from the
part, and carries on from that layer. Check the layer first (measure the part: each layer is 0.2 mm) and watch the
start. The command-line version: `python3 -m xyzprint resume-from part.gcode --layer 21`.

The layer shown is an estimate from the printer's percent (see `docs/hardware-notes.md`).

## How it works

| File | What |
|---|---|
| `xyzprint/threew.py` | G-code ↔ `.3w`: header AES-128-CBC, body AES-256-ECB, CRC-32, body at byte 8192 |
| `xyzprint/printer.py` | USB protocol: `XYZv3/query=a`, `XYZv3/upload=…` + 8 KB blocks, actions |
| `xyzprint/slicer.py`, `profiles/` | PrusaSlicer command line + the mini w+ profile |
| `xyzprint/jobs.py` | the safety net: black box per print, where it is, stall/error watch, alerts |
| `xyzprint/library.py` | Up next / History, and deleting from the list |
| `xyzprint/resume.py` | G-code that finishes a stopped print from a given layer |
| `xyzprint/mesh.py` | rotate / scale an STL before slicing, so the plate view is what prints |
| `xyzprint/web.py`, `xyzprint/ui/index.html` | the app's local server and page (three.js) |
| `desktop/` | the Mac app: a native window onto the local server (`build.sh`) |
| `docs/hardware-notes.md` | what we learned on the real printer |

The `.3w` format and the USB protocol were documented by the open-source
[miniMover](https://github.com/reality-boy/miniMover) project (MIT). xyzprint is a separate implementation in
Python; thanks to its author for the protocol notes. The slicer profile's start and end G-code follow settings
mini w+ owners shared on [SoliForum](https://www.soliforum.com/topic/18403/cura-settings-for-da-vinci-printers/).

Not affiliated with XYZprinting. Use at your own risk: it drives a heated nozzle and motors.

## License

MIT
