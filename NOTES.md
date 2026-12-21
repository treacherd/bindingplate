# PyLabRobot: notes

Notes on PyLabRobot made while building bindingplate.
PyLabRobot 0.2.2, Python 3.11, in `.venv/` (run scripts with `.venv/bin/python`).

## The four ideas (2026-12-20)

1. **The deck is a tree of resources.** Deck → carriers (on rails) → tip
   racks / plates / troughs → tip spots / wells. Each resource knows its size
   and position, so the robot can compute where to move.
2. **One LiquidHandler, many backends.** The protocol code is the same for a
   real Hamilton STAR (`STARBackend`), an Opentrons OT-2, a Tecan EVO, or a
   simulation (`LiquidHandlerChatterboxBackend`, which prints each step).
   Swapping the backend is the only change between simulation and real robot.
3. **Tracking.** With `set_tip_tracking(True)` and `set_volume_tracking(True)`
   PyLabRobot models every tip and every well's volume, and refuses impossible
   steps before a robot would do them:
   - aspirating from an empty well → `TooLittleLiquidError`
   - picking up a tip with a tip already on → `HasTipError`
   Starting volumes must be set: `container.tracker.set_volume(uL)`.
4. **Everything is per channel and async.** The robot has several pipetting
   channels (8 here), so operations take LISTS: one entry per channel
   (`aspirate([trough], vols=[100])`). Each call is `await`ed, because a real
   robot takes time to move.

## Gotchas met so far

- Labware names are being renamed to a consistent spelling:
  `Cor_96_wellplate_360ul_Fb` → `cor_96_wellplate_360uL_Fb` (DeprecationWarning
  tells you the new name).
- A trough is ONE container, not a plate of wells: pass `[trough]`, not
  `trough.get_item(0)`.
- `plate["A1"]` returns a list of wells (ready for the channel lists);
  `plate.get_well("A1")` returns the single well.
- `tracker.set_liquids(...)` is deprecated: use `tracker.set_volume(...)`.

## Files

- `hello.py`: one transfer, trough → A1, on a simulated STARlet.

## Building bindingplate (2026-12-20)

- `lh.serialize_state()` / `lh.deck.serialize_all_state()` save the whole robot
  model, which is what makes `resume` possible. One catch: JSON writes the
  channel numbers as text, so `load_state` fails with `KeyError: '0'` unless
  they are turned back into numbers.
- **Liquid in the tips is not part of a safe checkpoint.** A stop between a
  draw and its dispense leaves liquid in a tip; a real operator discards tips
  before resuming, so that liquid is gone. Buffer can be drawn again, liquid
  from a plate well cannot. Found by the test sweep, not by reasoning.
- A well legitimately receives **two** dispenses (buffer, then the dilution
  transfer), so "never dispense twice" is the wrong invariant; "never more
  often than the plan says" is the right one.
- After a failed pick-up PyLabRobot asks the backend
  `request_tip_presence()`; the plain simulator answers from its own model, so
  a fake failure must override it the way a real tip sensor would.
