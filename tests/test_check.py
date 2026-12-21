"""The pre-run check refuses runs the robot could not complete, and says why."""
import tempfile
import unittest
from pathlib import Path

from bindingplate.check import requirements
from bindingplate.settings import Design, Settings, load_designs

ROWS8 = "ABCDEFGH"


def designs(volume=200.0, n=8):
    return [Design(ROWS8[i], f"d{i}", 10.0, volume) for i in range(n)]


class Requirements(unittest.TestCase):
    def test_a_sound_run_passes(self):
        need, problems = requirements(designs(), Settings())
        self.assertEqual(problems, [])
        self.assertEqual(need["tips"], 96)            # 8 rows x 12 steps
        self.assertEqual(need["buffer_uL"], 8800.0)   # 8 x 11 x 100
        self.assertEqual(need["stock_per_design_uL"], 150.0)

    def test_too_little_stock(self):
        # 150 uL needed + 20 uL dead volume: 160 is not enough
        problems = requirements(designs(volume=160.0), Settings())[1]
        self.assertEqual(len(problems), 8)
        self.assertIn("needs 150 uL of stock", problems[0])

    def test_too_little_buffer(self):
        problems = requirements(designs(), Settings(trough_uL=5000.0))[1]
        self.assertTrue(any("buffer" in p for p in problems))

    def test_dead_volume_counts(self):
        # exactly the working volume, with nothing spare for what can't be reached
        s = Settings(trough_uL=8800.0, trough_dead_uL=5000.0)
        self.assertTrue(any("can't give up" in p for p in requirements(designs(), s)[1]))

    def test_wells_would_overflow(self):
        # 2-fold needs 100 uL transfers, so a well reaches 200 uL... still fine;
        # 300 uL final would reach 600 uL in a 360 uL well
        problems = requirements(designs(volume=350.0), Settings(final_uL=300.0))[1]
        self.assertTrue(any("they hold 360" in p for p in problems))

    def test_too_many_points_for_the_plate(self):
        problems = requirements(designs(), Settings(points=12))[1]
        self.assertTrue(any("points must be 2-11" in p for p in problems))

    def test_fold_must_dilute(self):
        self.assertTrue(any("fold must be above 1" in p
                            for p in requirements(designs(), Settings(fold=1.0))[1]))

    def test_one_design_is_allowed(self):
        self.assertEqual(requirements(designs(n=1), Settings())[1], [])


class DesignsFile(unittest.TestCase):
    def write(self, text):
        d = Path(tempfile.mkdtemp()) / "designs.csv"
        d.write_text(text)
        return d

    def test_reads_a_good_file(self):
        got = load_designs(self.write("row,design_id,stock_uM,volume_uL\n"
                                      "B,two,10,200\nA,one,5,150\n"))
        self.assertEqual([d.row for d in got], ["A", "B"])   # sorted into plate order
        self.assertEqual(got[0].channel, 0)
        self.assertEqual(got[1].channel, 1)

    def test_missing_column(self):
        with self.assertRaisesRegex(ValueError, "missing columns: volume_uL"):
            load_designs(self.write("row,design_id,stock_uM\nA,one,10\n"))

    def test_every_problem_is_reported_at_once(self):
        with self.assertRaises(ValueError) as e:
            load_designs(self.write("row,design_id,stock_uM,volume_uL\n"
                                    "Z,bad row,10,200\nA,one,10,200\nA,again,10,200\n"
                                    "B,negative,-1,200\n"))
        message = str(e.exception)
        self.assertIn("row 'Z' is not one of A-H", message)
        self.assertIn("row A is used twice", message)
        self.assertIn("above zero", message)

    def test_empty_file(self):
        with self.assertRaisesRegex(ValueError, "no designs"):
            load_designs(self.write("row,design_id,stock_uM,volume_uL\n"))


if __name__ == "__main__":
    unittest.main()
