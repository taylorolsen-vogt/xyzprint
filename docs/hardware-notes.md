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

## Still to check
- Real print time versus PrusaSlicer's estimate (the profile has no machine acceleration limits set).
- Z offset adjustment (`XYZv3/config=zoffset:get` / `set[n]`) is not in the app yet.
