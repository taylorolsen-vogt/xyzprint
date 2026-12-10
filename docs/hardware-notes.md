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

## Filament
- `XYZv3/action=load:new` does **not** answer `ok`: it streams `load:{"stat":"start"}`, `load:{"stat":"heat","extemp":"16"}`,
  then feeds. The state is 9530 while loading.
- The printer cannot pull filament up the guide tube: push it by hand until the extruder gears catch it.
- The mini w+ has no button to end loading: the software sends `XYZv3/action=load:cancel` when plastic comes out of the
  nozzle (the app's *Done*). If nothing is sent, the printer stops by itself after a few minutes.
- Unloading works the same way with `unload:new` / `unload:cancel`.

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

## Resuming a stopped print
- 12/10: the stuck rail was finished from layer 21 with `python3 -m xyzprint resume-from` (see `resume.py`): home X and
  Y first (the nozzle goes to the X0 edge, away from the part), then Z there, up 5 mm above the part, heat, prime,
  over the part, down to the layer, carry on. Before it runs our file the printer heats to 210 °C and taps the bed at
  the front-left edge on its own.
- What the printer's percent measures: on the frozen print, 74% matched the share of filament extruded *counting
  every un-retract* at the layer it stopped on (73.8%). Not bytes (51%), not commands (52%), not net filament (85%).
  One print so far; `jobs/` records every print's status so later prints can confirm it.

## Filament
- Our cartridge is refilled by hand from other spools, so the chip's "filament left" means nothing: the app no longer
  shows it. The chip still counts down, and at zero the printer stops with "cartridge empty (0029)": the safety net
  treats that like any other stop.

## Cooling and layer bonding
- 12/10: a 120 x 12 x 8 mm rail (PLA, 200 °C, fan 100% from layer 2) split between layers about 1 mm above the bed
  and the top layers curled up at the end; the bottom stayed stuck to the tape. ~1 mm is where the 4 solid bottom
  layers end and the 20% sparse infill begins (the weakest bond). Profile changed to 210 °C, fan off for the first
  3 layers, then 35% (up to 100% only on layers faster than 30 s, and bridges). Result: next print.
