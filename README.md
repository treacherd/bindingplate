# bindingplate

Prepares a 96-well **dose-response plate** on a liquid handler — one protein
design per row, an 11-point 3-fold dilution series across the plate, a
buffer-only blank in the last column — and keeps working when the robot
fails. Written in Python against
[PyLabRobot](https://github.com/PyLabRobot/pylabrobot), the open-source
hardware-agnostic lab automation library.

It runs here on a **simulated Hamilton STARlet**. The same protocol code drives
a real STAR, an Opentrons OT-2 or a Tecan EVO by changing the backend: that is
PyLabRobot's design, and the reason the protocol never mentions a brand.

```
$ python -m bindingplate run designs.csv --faults faults/dispense.toml
Needs: 96 tips (+96 spares), 8.8 mL buffer, 150 uL of each stock;
       11-point 3-fold series, 50 uL transfers
Check passed: dry run completed, every well as planned.

      1  2  3  4  5  6  7  8  9 10 11 12
  A   o  o  o  o  o  o  o  o  o  o  o  o   binder-001
  B   o  o  o  o  o  o  o  o  o  o  o  o   binder-002
  C   o  o  o  o  o  o  o  o  o  o  o  o   binder-003
  D   o  o  o  o  X  -  -  -  -  -  -  o   binder-004
  E   o  o  o  o  o  o  o  o  o  o  o  o   binder-005
  F   o  o  o  o  o  o  o  o  o  o  o  o   binder-006
  G   o  o  o  o  o  o  o  o  o  o  o  o   binder-007
  H   o  o  o  o  o  o  o  o  o  o  o  o   control-wt
    o ok   X invalid   - skipped
  row D stopped: step 6: dispense into D5 failed

89 ok, 1 invalid, 7 skipped. Report: runs/.../run_report.csv
```

One channel's dispense failed. That design's series stops; the other seven
finish; the well whose volume is unknown is marked `invalid` and **never
dispensed into again**. A data pipeline reading `run_report.csv` drops that
well instead of trusting it.

## Why it is built this way

Physical systems fail in ways software does not, and the cost of a wrong
recovery is not a crash but *plausible, wrong numbers*. So every rule below
follows from what the liquid is actually doing:

| failure | what is physically true | what the program does |
|---|---|---|
| tip pick-up fails | no liquid has moved | retry that channel with spare tips, then stop its row |
| draw fails (no liquid, clot, bubble) | the liquid is still in the well | discard the tip, mount a fresh one, draw again; then stop the row |
| dispense fails | some, all or none of it arrived — unknowable | never dispense there again; mark the well `invalid` and stop its row |
| the program stops mid-operation | what the robot did is unknown | on resume, settle it by what it was: tips are re-checked by sensor and redone; an unconfirmed dispense writes its wells off |
| the program stops between operations | the next operation never started | resume and carry on — but see below |

The last one is the case that is easy to get wrong, and the test sweep found
it. A stop can land **between a draw and its dispense**, with the liquid
already in the tips. Tips are not trusted across a stop, so they are
discarded and that liquid is gone. Buffer can simply be drawn again; liquid
taken from a plate well cannot, because the well has already given it up, so
the well it was heading for is written off. The alternative — drawing again
from a well that is now 50 µL short — would silently produce a wrong
concentration.

**A failed row costs one design, not the plate.** The other rows carry on, so
an overnight run is still worth starting.

**Nothing is trusted that was not confirmed.** After every operation the
program writes a checkpoint: the full robot model (every tip, every well's
volume) plus the run state, replaced atomically so a stop mid-write cannot
corrupt it. `resume` reads only those files, as a fresh process would.

## Before the robot moves

`check` refuses runs that cannot finish, with the arithmetic in the message:

```
$ python -m bindingplate check designs.csv
  PROBLEM  design binder-003 (row C): needs 150 uL of stock plus 20 uL dead
           volume; the source well holds 160
  PROBLEM  buffer: the run needs 8800 uL plus 5000 uL the trough can't give
           up; it holds 10000 uL
Check failed: nothing was run.
```

It checks tip count and tip capacity, buffer and stock including dead volume,
and that no well overflows while it is being diluted (a well briefly holds
150 µL of a 360 µL maximum). It then runs the **whole plan on the simulator**
with PyLabRobot's tip and volume tracking on, which refuses anything
physically impossible. Only then does the robot move.

## Commands

```
python -m bindingplate plan                       # the 69 operations, numbered
python -m bindingplate check designs.csv          # arithmetic + dry run; the robot is untouched
python -m bindingplate run designs.csv [--faults faults/dispense.toml]
python -m bindingplate resume runs/2026-12-20_1830
python -m bindingplate report runs/2026-12-20_1830
```

`designs.csv` is what a scientist edits:

```csv
row,design_id,stock_uM,volume_uL
A,binder-001,10,200
```

Every problem in it is reported at once, not one per run.

## Simulating failure

Failures are injected by a backend that fails on cue and otherwise behaves
like the simulator, raising the same per-channel `ChannelizedError` a real
Hamilton raises — so PyLabRobot commits the channels that worked and rolls
back the ones that failed, exactly as with hardware. It also answers tip-presence
queries the way a real tip sensor would after a failed pick-up, rather than
from its own optimistic model.

```toml
# faults/aspirate.toml
[[fault]]
kind = "aspirate"   # pick_up | aspirate | dispense | crash
step = 7
channels = [4]      # 0 = row A ... 7 = row H
times = 5           # consecutive failures
```

## Setup

Python 3.11 or newer:

```
python -m venv .venv && .venv/bin/pip install -r requirements.txt
```

## Tests

42 tests, no hardware and no network (`python -m unittest discover -s tests -t .`):

- the plan's arithmetic: volumes, concentrations, tip counts, and that every
  well ends at its planned volume
- the check refusing each kind of impossible run, and every error in a bad
  CSV reported at once
- each failure type: the row that fails, the rows that must not be affected,
  and the wells written off
- **a stop at every one of the 27 operations of a short series, in both
  modes, each resumed to the end**: no well is ever dispensed into more often
  than the plan says, and every well still called `ok` holds exactly its
  planned volume

That sweep is what found the draw-then-stop case above.

## Layout

```
bindingplate/settings.py   designs.csv and the assay settings
bindingplate/plan.py       the protocol as data, built before anything moves
bindingplate/deck.py       the simulated STARlet: tips, plates, trough
bindingplate/faults.py     the backend that fails on cue
bindingplate/runner.py     execution, recovery, checkpoints, resume
bindingplate/check.py      the pre-run check and the dry run
bindingplate/report.py     per-well status, the plate picture
tests/                     unittest
DESIGN.md                  the design and the decisions behind it
NOTES.md                   learning notes on PyLabRobot itself
```

A run folder holds `inputs.json`, `state.json` (the checkpoint),
`journal.jsonl` (every operation, fault and recovery, timed),
`robot_log.jsonl` (what the robot physically did, channel by channel) and
`run_report.csv`.

## Not in scope

Real hardware; plate readers, incubators and robot arms; scheduling several
plates at once; liquid classes (viscosity, flow rates) beyond defaults.

## How it was made

I am a chemist moving into lab automation, and I had not used PyLabRobot
before this. I set the goal (a realistic plate preparation that survives
robot failures) and directed Claude Code, which wrote the code and did
most of the design work; I checked the results. It was built in a day
to see how far that approach could get. `DESIGN.md` explains the design, and
`NOTES.md` holds notes on PyLabRobot made while building it, including the
quirks of version 0.2.2. It has only run on the simulator, not on hardware.
