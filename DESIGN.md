# Design: a binding-assay plate, set up by robot, that survives failures

Working name: **bindingplate**. Status: proposed 2026-12-20, awaiting decisions
(marked **DECIDE**).

## What it does

Prepares a 96-well plate for a binding (dose-response) assay of up to 8
protein designs on a liquid handler, through PyLabRobot. A scientist (or an
upstream system) gives a CSV of designs; the tool plans the run, checks it,
runs it, and reports the state of every well. When the robot fails mid-run,
it recovers where it safely can, and marks the wells it cannot vouch for.

## The plate

One design per row, so all 8 channels work along a column at once:

```
        1     2     3   ...  11      12
  A   stock  1:3   1:9  ... 1:3^10  blank     design 1
  B   stock  1:3   1:9  ... 1:3^10  blank     design 2
  ...
  H   stock  1:3   1:9  ... 1:3^10  blank     design 8
```

- **DECIDE** 11-point, 3-fold series (spans about 59,000-fold), column 12 a
  buffer-only blank. Replicates = run more plates.
- Every well ends at 100 uL. Column 1 starts at 150 uL of stock; each step
  moves 50 uL into 100 uL of buffer (1:3) and mixes; the extra 50 uL taken
  from column 11 is discarded, so all wells match.

## Input

`designs.csv`: one line per design:

```
row,design_id,stock_uM
A,EGFR-binder-001,10
B,EGFR-binder-002,10
```

Settings (points, fold, volumes) in `settings.toml`, defaulting to the above.

## Deck (simulated Hamilton STARlet)

- tip carrier: 2 racks of 300 uL tips
- plate carrier: source plate (design stocks in column 1), assay plate,
  buffer trough
- trash for used tips

## The run, step by step

| step | what | tips |
|---|---|---|
| 1 | buffer, 100 uL, into columns 2-12 (8 channels at once) | 1 set, reused: buffer only |
| 2 | stock, 150 uL, source col 1 → assay col 1 | fresh set |
| 3-12 | 50 uL col *i* → col *i+1*, mix 3x | fresh set each step (no carry-over) |
| 13 | 50 uL out of col 11 to trash | same set as step 12 |

Tips: 8 × 12 sets = 96, one full rack (the second rack is the spare for
retries).

## Architecture: plan, check, run

1. **Plan**: the protocol is built as data first: a list of `Step`s (what,
   which channels, from where, to where, how much, which tips). Nothing moves.
2. **Check (dry run)**: before the robot moves, the plan is checked:
   enough tips (with spares), enough buffer and stock including dead volume,
   no well over its capacity, every volume within the tips' range. Then the
   whole plan runs once on the simulator with PyLabRobot's tracking on, which
   catches anything physically impossible. A failed check stops the run with
   a plain message ("design C: needs 165 uL of stock, source well holds 120").
3. **Run**: the steps are executed with the recovery rules below; after every
   step the deck state and a journal line are saved.

## Error recovery

Failures are injected by a **FaultyBackend**: the simulator with a script of
faults ("tip pickup fails on channel 3 at step 5", "aspirate finds no liquid
on channel 2 at step 7"), raising the same per-channel `ChannelizedError` a
real robot raises. PyLabRobot rolls back the failed channels' tracking, so
the model stays truthful.

| failure | what it means | response |
|---|---|---|
| tip pickup fails | bad or missing tip | retry that channel with a spare tip (up to 2), then give up on that row |
| aspirate fails | no liquid / clot / bubble | the liquid is still in the well: return the tip's contents, retry once with a fresh tip; if it fails again, stop that row |
| dispense fails | how much reached the well is unknown | never retry into that well: discard the tip to trash, mark the well and everything after it in that row as invalid |
| whole run stops (crash, power, Ctrl-C) | | `resume`: reload the saved deck state and the journal, skip finished steps, and carry on. No well is dispensed into twice |

**DECIDE** A failed row stops (its remaining dilutions are skipped) while the
other 7 rows carry on: one bad design never costs the whole plate.

## Output

- `run_report.csv`: every well: design, intended concentration, volume,
  status (`ok` / `invalid` / `skipped`) and why: what a data pipeline needs to
  drop bad wells instead of trusting them.
- `journal.jsonl`: every step and every failure, with times (observability).
- A printed plate picture: which wells are good.

## Tests (unittest, no robot)

- plan arithmetic: volumes, concentrations, tip counts
- check refuses: too little stock, too few tips, over-full wells
- a clean run: every well 100 uL, at the intended concentration
- each failure kind: other rows unaffected, bad wells marked, no well
  over- or under-filled by the recovery
- crash at every step in turn, then resume: same final plate as an
  uninterrupted run, never a double dispense

## Commands

```
python -m bindingplate check designs.csv           # plan + dry run, no robot
python -m bindingplate run designs.csv [--faults faults.toml]
python -m bindingplate resume                      # after a stop
```

## Not in scope (say so in the README)

Real hardware; plate reader and robot arm; scheduling several plates;
liquid classes (viscosity, flow rates) beyond defaults.

## Added during the build (2026-12-20)

- **Stopped between a draw and its dispense.** The liquid is in the tips, which
  are discarded after a stop. Buffer is drawn again; liquid from a plate well
  is lost and its destination well is written off (drawing again from a well
  that is now short would give a silently wrong concentration).
- **Confirmed operations, not whole steps.** A well is finished when every
  operation touching it has been confirmed, so a draw confirmed just before a
  stop still counts and the well is not written off with the rest of its step.
