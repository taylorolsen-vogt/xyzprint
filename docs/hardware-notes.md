# Notes from the real printer

A log of what the da Vinci mini w+ actually did, so the next person (or the next change) doesn't have to rediscover it.

Printer: da Vinci mini w+, model `dv1MW0C000`, firmware 1.2.6 (`V:5.2.4`), macOS USB port `/dev/cu.usbmodem*`.

## Status query
`XYZv3/query=a` answers lines like `j:9511,0` (state), `t:1,16,0` (nozzle now, target), `f:1,31307`
(filament left on the cartridge chip, mm), `o:p8,t1,c1,a+` (upload block = 8 KB), `z:210` (stored Z offset × 100),
ending with `$`. Idle is state 9511.

## Printing
- Our `.3w` files (header AES-128-CBC, body AES-256-ECB, keys from miniMover's notes) were accepted on the first try.
- Upload: `XYZv3/upload=temp.gcode,<size>\n`, then 8 KB blocks `[index][length][data][0]` (big-endian words),
  each answered `ok`, then `XYZv3/uploadDidFinish`.
- After a job (finished or cancelled) the printer sits in state **9509** until it gets `XYZv3/config=print[complete]`
  ("bed cleared"); a new upload is refused until then. The app's *Print* sends it after the user confirms the bed is clear.
- **Orientation:** a test "F" sliced at the bed centre came out **rotated 180°** compared with the slicer's view (the
  printer's front is the slicer's y = 150 side). Not mirrored, so parts print true; the app's view looks from that side.
- First layer: PLA did not stick well on bare tape; with glue stick it printed cleanly.

## Filament
- `XYZv3/action=load:new` does **not** answer `ok`: it streams `load:{"stat":"start"}`, `load:{"stat":"heat","extemp":"16"}`,
  then feeds. The state is 9530 while loading.
- The printer cannot pull filament up the guide tube: push it by hand until the extruder gears catch it.
- The mini w+ has no button to end loading: the software sends `XYZv3/action=load:cancel` when plastic comes out of the
  nozzle (the app's *Done*). If nothing is sent, the printer stops by itself after a few minutes.
- Unloading works the same way with `unload:new` / `unload:cancel`.
- Our cartridge is refilled by hand from other spools, so the chip's "filament left" means nothing: the app no longer
  shows it. The chip still counts down, and at zero the printer refuses to start a print with "cartridge empty (0029)"
  (see Errors, 12/12): the app alerts that the print did not start.

## Open filament firmware (no more chip counter)
- XYZ released firmware 3.2.7 for the mini w+ that drops the cartridge chip check. Owners on SoliForum (topics 19482 and
  19483) report printing with no tag at all. One says WiFi stopped working with it; USB is fine.
- Two variants, told apart by `XYZv3/query=p`: `dv1MW0C000` (Qualcomm, ours) and `dv1MW0C010` (Telit). XYZ's site is
  gone; the guide is at support.fabistron.com (`da Vinci mini w+(EN).pdf`) and links the updater for each variant.
- The updater (a small .NET program) sends `XYZv3/firmware=<name>,<size>`, then the same 8 KB blocks as a print, then
  `XYZv3/uploadDidFinish`. It skips the first 16 bytes of the image built into it (a label, `dv1MW0C000+x.x.x`).
  `python3 -m xyzprint firmware FILE.bin` does the same; XYZ's "Downgrade to 1.2.7" updater works the same way.
- The separate `3FM3W_00_FW_V3.2.7.bin` is not the same bytes: XYZ's note says to cut 32 bytes off it for the USB tool.
- 12/12: installed on ours (1.2.6 -> 3.2.7) with `python3 -m xyzprint firmware` and the image cut out of the updater.
  Sending took about 35 s, then the printer restarted by itself. It answered once, went quiet over USB for over a minute,
  and was steady about 2.5 minutes after the restart. Serial number unchanged, idle, no error, and the "filament left"
  now reads 1100 m although the chip says 0.
- 12/12: first print on 3.2.7 (calibration/test_F.stl, our usual .3w): accepted, heated and ran to the end.

## How a print ends
- In every finished print logged (12/10-12/12, both firmwares) the status goes: 9505 "printing" with the nozzle target at
  0 and no error (the end G-code's `M104 S0`), about 10-20 s of silence, 9511 idle. After the 12/12 print it was at 9509
  "bed not cleared" when checked a few minutes later. A jam also drops the target to 0, but with an error number.
- The percent moves in steps of about 27 KB of G-code: 1% on a 2.7 MB part, but 0, 36, 73 on a 74 KB one, which then ends
  without ever showing 97. So the safety net goes by the heater, not only by the percent.

## Print time
- 12/10, 04_rail_right with the 210 °C / gentle-fan profile: PrusaSlicer said 51 min 56 s; upload to "finished" took
  63 min 38 s (about 1.23x, including heating and the printer's own bed taps). Printed well.

## Still to check
- Whether the ~1.23x print-time ratio holds on bigger parts (the profile has no machine acceleration limits set).
- Z offset adjustment (`XYZv3/config=zoffset:get` / `set[n]`) is not in the app yet.

## Errors
- The status line `e:` carries error numbers like `1073742344` (= `0x40000208`); the low 16 bits name the error
  (table in `printer.py`, from miniMover's notes). `e:0` means none.
- Commands answer `ok`, or `E0` / `E1` when the printer refuses. It never says why (miniMover's notes don't either).
  On 12/10 `E0` came back for *resume* while the printer was not paused (stuck on an error).
- 12/10, part 4 of a run of small prints: the print **froze at 74%** with `e:1073742344` = cartridge chip write
  error (XYZ code 0007). The printer kept reporting state 9505 "printing" with the nozzle held at 200 °C, but progress
  stopped and the time left kept growing. `print[pause]` answered `ok` without changing the state; `print[resume]`
  answered `E0` (refused). The printer writes the filament left to the cartridge chip as it prints; when that write
  fails it stops. The cartridge read 17.1 m left at the time.
- Switching the printer off and on cleared the error (`e:0`, state 9511 idle) and kept the part on the bed.
- 12/10, 02_pan_r at 76% (layer 21 of 24): **filament jam** (`e:1073742339`, low bits `0x0203`) after a hand
  filament swap. Same hold as the chip error: state 9505 "printing", but this time the heater went **off** (target 0)
  and the nozzle cooled. `print[resume]` E0, `print[pause]` ok but no change, a new upload "busy". Off and on cleared
  it (idle, `e:0`); the layer-21 resume went up about 6 s later and the part finished. The app now says so on the
  banner and won't try a resume while the printer is holding.

- 12/11, 06_middle_l at 14% (83 min in): the printer **stopped answering over USB** (port still listed, zero bytes
  back to `query=a`) while it kept printing from its own memory. The Mac was awake. Cause unknown.
  The part finished. The port vanished at 18:29 (printer off); the printer's last time left pointed to 18:21. The app
  now uses that: silent, but powered at least until its own finish time = finished, and the part moves to History.
- 12/12, 07_middle_r: with the chip's count at 0.0 m the printer took the upload, then sat in 9500 "starting" with a cold
  nozzle and `e:1073742343` (cartridge empty, 0029). It never started. The day before, 06_middle_l went on past a count
  of 0.6 m at 14% and finished, so zero seems to block a *start*, not a print already going (one case).
- 12/12, 07_middle_r at 62% (about 51 mm up): **filament jam** again (`0x0203`) at a hand filament swap, with the USB cable
  unplugged since 30%. Both jams so far came at a hand swap. The app saved the resume layer from its last reading before
  the cable came out (layer 18, 3.7 mm) instead of the percent in the jam's own status (layer 262, 52.5 mm). Fixed.
- Resumes have only been tried on parts about 4 mm tall. On a tall part the nozzle still goes down to the bed to home,
  beside the part: check that the print head clears it first.

## Resuming a stopped print
- 12/10: the stuck rail was finished from layer 21 with `python3 -m xyzprint resume-from` (see `resume.py`): home X and
  Y first (the nozzle goes to the X0 edge, away from the part), then Z there, up 5 mm above the part, heat, prime,
  over the part, down to the layer, carry on. Before it runs our file the printer heats to 210 °C and taps the bed at
  the front-left edge on its own.
- What the printer's percent measures (the status has no layer or height, only `d:percent,elapsed,remaining`):
  two prints on 12/10 fit **filament fed so far, net of retractions, over the `total_filament` in the .3w header**.
  The frozen rail said 74%: by that rule layer 19 starts at 74.2% (so it most likely stopped at layer 18/19, not 21
  as we thought at the time). The resumed rail, whose header still carried the whole part's total, finished just
  after showing 13% (the rule gives 15.5% at the end). Ruled out: bytes, G-code commands, and filament counting
  every un-retract (fit the first print, but would have ended the resume at ~95%). The percent also moves in jumps
  (8% to 13% in 30 s), so the app treats the layer as an estimate and leans one layer high.
- The resumed rail from layer 21 therefore probably started ~0.4 mm above the real top of the base (layers 19-20,
  Z 3.9-4.1, may never have printed).
- Track record so far: the rail, resumed about 27 min after it froze, **did not survive** (it also likely started 0.4 mm
  high and was on the old 200 °C / full-fan profile, so the cause is unclear). The pan, resumed about 3 min after its
  jam, came out fine. Two cases are not enough to say how long a stopped print can wait.
- 12/10, 02_pan_r resumed from layer 21: the printer ended at 25%; the rule gives 25.66% for that file. The safety
  net used to call a print finished only at 97%, so it logged the finished resume as stopped. It now works out each
  file's own end percent (`end_pct` in `jobs.py`).
- Resume files now heat to the temperature the sliced file used (they used to default to 205 °C).


## Cooling and layer bonding
- 12/10: a 120 x 12 x 8 mm rail (PLA, 200 °C, fan 100% from layer 2) split between layers about 1 mm above the bed
  and the top layers curled up at the end; the bottom stayed stuck to the tape. ~1 mm is where the 4 solid bottom
  layers end and the 20% sparse infill begins (the weakest bond). Profile changed to 210 °C, fan off for the first
  3 layers, then 35% (up to 100% only on layers faster than 30 s, and bridges). Result: next print.
