"""The arithmetic of the plan, before any robot is involved."""
import unittest

from bindingplate.plan import build_ops, intended, n_steps, ops_touching
from bindingplate.settings import Settings


class Volumes(unittest.TestCase):
    def test_transfer_gives_the_fold(self):
        s = Settings(fold=3.0, final_uL=100.0)
        # 50 uL into 100 uL of buffer = 150 uL holding one part in three
        self.assertEqual(s.transfer_uL, 50.0)
        self.assertEqual(s.stock_uL, 150.0)

    def test_two_fold(self):
        s = Settings(fold=2.0, final_uL=100.0)
        self.assertEqual(s.transfer_uL, 100.0)   # 100 into 100 = half

    def test_every_well_ends_at_the_final_volume(self):
        s = Settings()
        # a middle point: gets final_uL of buffer, takes in a transfer, gives one on
        self.assertEqual(s.final_uL + s.transfer_uL - s.transfer_uL, s.final_uL)
        # the first point: stock in, one transfer out
        self.assertEqual(s.stock_uL - s.transfer_uL, s.final_uL)


class Concentrations(unittest.TestCase):
    def test_series(self):
        s = Settings(points=11, fold=3.0)
        self.assertEqual(intended(s, 10.0, 1), 10.0)
        self.assertAlmostEqual(intended(s, 10.0, 2), 10.0 / 3)
        self.assertAlmostEqual(intended(s, 10.0, 11), 10.0 / 3 ** 10)

    def test_blank_is_zero(self):
        s = Settings()
        self.assertEqual(intended(s, 10.0, s.blank_column), 0.0)

    def test_span(self):
        s = Settings(points=11, fold=3.0)
        span = intended(s, 10.0, 1) / intended(s, 10.0, 11)
        self.assertAlmostEqual(span, 3 ** 10)     # about 59,000-fold


class Ops(unittest.TestCase):
    def test_one_step_per_point_plus_buffer(self):
        s = Settings(points=11)
        self.assertEqual(n_steps(s), 12)          # buffer, stock, 10 dilutions
        self.assertEqual(max(op.step for op in build_ops(s)), 12)

    def test_tips_are_one_column_per_step(self):
        s = Settings(points=11)
        steps = {op.step for op in build_ops(s) if op.kind == "pick_up"}
        self.assertEqual(steps, set(range(1, 13)))   # a fresh set every step

    def test_buffer_goes_to_every_column_but_the_first(self):
        s = Settings(points=11)
        cols = [op.column for op in build_ops(s)
                if op.step == 1 and op.kind == "dispense"]
        self.assertEqual(cols, list(range(2, 13)))

    def test_last_point_has_its_excess_removed(self):
        s = Settings(points=11)
        out = [op for op in build_ops(s)
               if op.kind == "aspirate" and op.column == 11 and op.source == "assay"]
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0].volume, s.transfer_uL)

    def test_every_assay_well_is_accounted_for(self):
        s = Settings(points=11)
        touch = ops_touching(build_ops(s))
        self.assertEqual(set(touch), set(range(1, 13)))   # every column, blank included
        self.assertEqual(len(touch[12]), 1)               # the blank: buffer, nothing else
        # column 1: stock in, one transfer out
        self.assertEqual(len(touch[1]), 2)
        # a middle column: buffer in, transfer in, transfer out
        self.assertEqual(len(touch[5]), 3)

    def test_mixing_only_on_dilution_transfers(self):
        mixed = {op.step for op in build_ops(Settings()) if op.mix}
        self.assertEqual(mixed, set(range(3, 13)))


if __name__ == "__main__":
    unittest.main()
