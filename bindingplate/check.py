"""Before the robot moves: is the run possible?

Two checks. The arithmetic says what the run needs (tips, buffer, stock) and
whether the deck can supply it. The dry run then performs the whole plan on
the simulator with PyLabRobot's tip and volume tracking on, which refuses any
step that is physically impossible.
"""
from __future__ import annotations

import tempfile

from pylabrobot.resources import cor_96_wellplate_360uL_Fb, hamilton_1_trough_200mL_Vb
from pylabrobot.resources import hamilton_96_tiprack_300uL

from .plan import n_steps
from .settings import Design, Settings


def requirements(designs: list[Design], s: Settings) -> tuple[dict, list[str]]:
    problems: list[str] = []
    n = len(designs)
    tip_max = hamilton_96_tiprack_300uL("t").get_item("A1").make_tip().maximal_volume
    well_max = cor_96_wellplate_360uL_Fb("p").get_well("A1").max_volume
    trough_max = hamilton_1_trough_200mL_Vb("b").max_volume

    if s.fold <= 1:
        problems.append(f"fold must be above 1 (is {s.fold:g})")
        return {}, problems
    if not 2 <= s.points <= 11:
        problems.append(f"points must be 2-11: the plate has 12 columns and one is the blank "
                        f"(is {s.points})")
        return {}, problems

    buffer = n * s.points * s.final_uL          # columns 2..blank, every row
    need = {
        "designs": n,
        "tips": n * n_steps(s),
        "spare_tips": 96,
        "buffer_uL": buffer,
        "stock_per_design_uL": s.stock_uL,
        "transfer_uL": s.transfer_uL,
    }

    if buffer + s.trough_dead_uL > s.trough_uL:
        problems.append(f"buffer: the run needs {buffer:g} uL plus {s.trough_dead_uL:g} uL the "
                        f"trough can't give up; it holds {s.trough_uL:g} uL")
    if s.trough_uL > trough_max:
        problems.append(f"buffer: {s.trough_uL:g} uL is more than the trough's {trough_max:g} uL")
    for d in designs:
        if d.volume_uL < s.stock_uL + s.source_dead_uL:
            problems.append(f"design {d.design_id} (row {d.row}): needs {s.stock_uL:g} uL of stock "
                            f"plus {s.source_dead_uL:g} uL dead volume; the source well holds "
                            f"{d.volume_uL:g}")
        if d.volume_uL > well_max:
            problems.append(f"design {d.design_id} (row {d.row}): {d.volume_uL:g} uL won't fit a "
                            f"{well_max:g} uL source well")
    peak = max(s.stock_uL, s.final_uL + s.transfer_uL)
    if peak > well_max:
        problems.append(f"wells: they reach {peak:g} uL while diluting; they hold {well_max:g}")
    if s.stock_uL > tip_max:
        problems.append(f"tips: one draw of {s.stock_uL:g} uL is more than a tip holds ({tip_max:g})")
    if s.mix_uL > tip_max:
        problems.append(f"tips: mixing {s.mix_uL:g} uL is more than a tip holds ({tip_max:g})")
    return need, problems


async def dry_run(designs: list[Design], s: Settings) -> list[str]:
    """The whole plan on the simulator, no faults. Returns problems found."""
    from .report import counts
    from .runner import Runner
    with tempfile.TemporaryDirectory() as tmp:
        r = await Runner.start(tmp, designs, s)
        try:
            await r.run()
        except Exception as e:   # anything PyLabRobot refuses
            op = r.ops[r.state.next_op]
            return [f"dry run stopped at operation {op.i} (step {op.step}, {op.kind}, "
                    f"{op.note}): {type(e).__name__}: {e}"]
        finally:
            await r.stop()
        c = counts(r)
        if c["ok"] != len(designs) * s.blank_column:
            return [f"dry run finished but not every well is right: {c}"]
    return []
