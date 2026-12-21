"""Stopping and resuming: the run can be interrupted anywhere and picked up
again without ever putting liquid in a well twice.

The sweep uses a short 4-point series (27 operations) so that every operation
can be tested in both stop modes in a few seconds; the full 11-point plate is
spot-checked at the awkward operations.
"""
import unittest

from bindingplate.plan import build_ops
from tests.helpers import (Settings, counts, crash_and_resume, over_dispensed, run,
                           status, volumes)

SHORT = Settings(points=4)
SHORT_OPS = len(build_ops(SHORT))
SHORT_WELLS = 8 * SHORT.blank_column


def liquid_in_the_tips(i: int, ops) -> int | None:
    """If stopping before operation i leaves liquid in the tips that cannot be
    drawn again (it came from a plate well, which has already given it up),
    the column it was heading for; otherwise None. Buffer can be redrawn."""
    if i >= len(ops) or ops[i].kind != "dispense":
        return None
    draw = next(o for o in reversed(ops[:i]) if o.kind == "aspirate")
    return None if draw.source == "trough" else ops[i].column


class CleanStop(unittest.IsolatedAsyncioTestCase):
    """Stopped between operations. Nothing was in flight, so the only thing that
    can be lost is liquid already drawn into the tips: tips are discarded after a
    stop, so a draw from a plate well is gone and its well is written off."""

    async def test_every_operation(self):
        ops = build_ops(SHORT)
        for i in range(SHORT_OPS):
            lost = liquid_in_the_tips(i, ops)
            with self.subTest(stopped_before=i, lost_column=lost):
                r = await crash_and_resume(i, "before", settings=SHORT)
                try:
                    self.assertEqual(over_dispensed(r), {})
                    states = volumes(r), status(r)
                    for well, state in states[1].items():
                        if state == "ok":
                            self.assertEqual(states[0][well], SHORT.final_uL, well)
                    if lost is None:
                        self.assertEqual(counts(r),
                                         {"ok": SHORT_WELLS, "invalid": 0, "skipped": 0})
                    else:
                        invalid = {w for w, s in states[1].items() if s == "invalid"}
                        self.assertEqual(invalid, {f"{row}{lost}" for row in "ABCDEFGH"})
                finally:
                    await r.stop()


class StopDuringAnOperation(unittest.IsolatedAsyncioTestCase):
    """Stopped mid-operation: what the robot did is unknown. Wells it may have
    touched are written off; every well still called ok must be trustworthy."""

    async def test_every_operation(self):
        for i in range(SHORT_OPS):
            with self.subTest(stopped_during=i):
                r = await crash_and_resume(i, "during", settings=SHORT)
                try:
                    self.assertEqual(over_dispensed(r), {})
                    vols, states = volumes(r), status(r)
                    for well, state in states.items():
                        if state == "ok":
                            self.assertEqual(vols[well], SHORT.final_uL, well)
                    self.assertTrue(r.state.finished)
                finally:
                    await r.stop()

    async def test_an_interrupted_dispense_is_written_off(self):
        # operation 42 of the full plan is the dilution 4->5 dispense
        r = await crash_and_resume(42, "during")
        try:
            s = status(r)
            self.assertEqual(s["A5"], "invalid")
            self.assertIn("volume unknown", r.state.invalid["A5"])
            self.assertEqual(s["A4"], "ok")      # its draw was confirmed before the stop
            self.assertEqual(counts(r), {"ok": 40, "invalid": 8, "skipped": 48})
        finally:
            await r.stop()

    async def test_an_interrupted_buffer_draw_costs_nothing(self):
        # operation 1 is a draw from the trough: no assay well is involved
        r = await crash_and_resume(1, "during")
        try:
            self.assertEqual(counts(r), {"ok": 96, "invalid": 0, "skipped": 0})
        finally:
            await r.stop()

    async def test_an_interrupted_tip_pickup_costs_nothing(self):
        r = await crash_and_resume(32, "during")     # tips for dilution 2->3
        try:
            self.assertEqual(counts(r), {"ok": 96, "invalid": 0, "skipped": 0})
            self.assertEqual(over_dispensed(r), {})
        finally:
            await r.stop()


class ResumeMatchesAnUninterruptedRun(unittest.IsolatedAsyncioTestCase):
    async def test_same_plate(self):
        clean = await run(settings=SHORT)
        try:
            expected = volumes(clean)
        finally:
            await clean.stop()
        for i in (0, 5, 11, 15, 20, SHORT_OPS - 1):
            with self.subTest(stopped_before=i):
                r = await crash_and_resume(i, "before", settings=SHORT)
                try:
                    self.assertEqual(volumes(r), expected)
                finally:
                    await r.stop()


if __name__ == "__main__":
    unittest.main()
