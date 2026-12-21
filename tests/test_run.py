"""The run itself: a clean plate, and one failure at a time."""
import unittest

from tests.helpers import (Fault, Settings, counts, designs, dispense_log, over_dispensed,
                           planned_dispenses, run, status, volumes)


class CleanRun(unittest.IsolatedAsyncioTestCase):
    async def test_every_well_is_ready(self):
        r = await run()
        try:
            self.assertEqual(counts(r), {"ok": 96, "invalid": 0, "skipped": 0})
            self.assertEqual(set(volumes(r).values()), {100.0})
            self.assertTrue(r.state.finished)
            self.assertEqual(r.state.stopped, {})
        finally:
            await r.stop()

    async def test_each_well_is_dispensed_into_exactly_as_planned(self):
        r = await run()
        try:
            planned = planned_dispenses(r)
            for well, n in dispense_log(r).items():
                self.assertEqual(n, planned[int(well[1:])], well)
            self.assertEqual(over_dispensed(r), {})
        finally:
            await r.stop()

    async def test_the_stocks_are_drawn_down(self):
        r = await run()
        try:
            left = r.lab.source.get_well("A1").tracker.get_used_volume()
            self.assertEqual(left, 50.0)       # 200 loaded, 150 taken
        finally:
            await r.stop()

    async def test_fewer_designs(self):
        r = await run(ds=designs(n=3))
        try:
            self.assertEqual(counts(r), {"ok": 36, "invalid": 0, "skipped": 0})
        finally:
            await r.stop()

    async def test_a_shorter_series(self):
        r = await run(settings=Settings(points=6, fold=2.0))
        try:
            self.assertEqual(counts(r), {"ok": 56, "invalid": 0, "skipped": 0})   # 8 x 7
        finally:
            await r.stop()


class TipFailure(unittest.IsolatedAsyncioTestCase):
    async def test_a_spare_tip_saves_the_row(self):
        r = await run([Fault("pick_up", step=5, channels=[2])])
        try:
            self.assertEqual(counts(r), {"ok": 96, "invalid": 0, "skipped": 0})
            self.assertEqual(r.state.spare_next, 1)      # one spare used
        finally:
            await r.stop()

    async def test_no_tip_will_go_on_so_the_row_stops(self):
        # fails more often than there are retries
        r = await run([Fault("pick_up", step=5, channels=[2], times=9)])
        try:
            self.assertEqual(list(r.state.stopped), ["C"])
            self.assertIn("no tip would go on", r.state.stopped["C"])
            # the other rows are untouched
            # row C keeps the wells it had finished: C1, C2 and its blank
            self.assertEqual(counts(r)["ok"], 87)        # 7 rows x 12, plus 3
            self.assertEqual(counts(r)["invalid"], 0)
            self.assertEqual(status(r)["C3"], "skipped") # it never gave its transfer on
        finally:
            await r.stop()


class AspirateFailure(unittest.IsolatedAsyncioTestCase):
    async def test_a_fresh_tip_recovers_it(self):
        # the liquid never left the well, so drawing again is safe
        r = await run([Fault("aspirate", step=4, channels=[1])])
        try:
            self.assertEqual(counts(r), {"ok": 96, "invalid": 0, "skipped": 0})
            self.assertEqual(volumes(r)["B4"], 100.0)
        finally:
            await r.stop()

    async def test_a_repeated_failure_stops_the_row(self):
        r = await run([Fault("aspirate", step=7, channels=[4], times=5)])
        try:
            self.assertEqual(list(r.state.stopped), ["E"])
            s = status(r)
            self.assertEqual(s["E4"], "ok")        # filled and drawn from already
            # E5 was filled, but the draw that would leave it at 100 uL failed,
            # so it holds 150 uL: right concentration, wrong volume
            self.assertEqual(s["E5"], "skipped")
            self.assertEqual(volumes(r)["E5"], 150.0)
            self.assertEqual(s["E6"], "skipped")   # never filled
            self.assertEqual(s["E12"], "ok")       # the blank is buffer only
            self.assertEqual(counts(r)["invalid"], 0)   # nothing was half-dispensed
        finally:
            await r.stop()


class DispenseFailure(unittest.IsolatedAsyncioTestCase):
    async def test_the_well_is_written_off_not_retried(self):
        r = await run([Fault("dispense", step=6, channels=[3])])
        try:
            s = status(r)
            self.assertEqual(s["D5"], "invalid")
            self.assertIn("volume unknown", r.state.invalid["D5"])
            self.assertEqual(s["D4"], "ok")        # confirmed before the failure
            self.assertEqual(s["D6"], "skipped")
            self.assertEqual(list(r.state.stopped), ["D"])
            # the key promise: D5 was never dispensed into again after the failure
            self.assertEqual(over_dispensed(r), {})
            self.assertLessEqual(dispense_log(r)["D5"], 1)   # buffer only, if that
        finally:
            await r.stop()

    async def test_the_other_rows_finish(self):
        r = await run([Fault("dispense", step=6, channels=[3])])
        try:
            self.assertEqual(counts(r)["ok"], 89)   # 7 rows x 12, plus D1-D4 and D12
            for row in "ABCEFGH":
                self.assertEqual(status(r)[f"{row}11"], "ok")
        finally:
            await r.stop()


class SeveralFailures(unittest.IsolatedAsyncioTestCase):
    async def test_rows_fail_independently(self):
        r = await run([Fault("pick_up", step=3, channels=[0]),              # recovers
                       Fault("aspirate", step=5, channels=[1], times=5),    # stops row B
                       Fault("dispense", step=8, channels=[6])])            # stops row G
        try:
            self.assertEqual(sorted(r.state.stopped), ["B", "G"])
            self.assertEqual(status(r)["A11"], "ok")        # recovered row finished
            self.assertEqual(status(r)["G7"], "invalid")
            self.assertEqual(over_dispensed(r), {})
        finally:
            await r.stop()


if __name__ == "__main__":
    unittest.main()
