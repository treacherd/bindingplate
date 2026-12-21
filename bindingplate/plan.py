"""The protocol as data: a flat list of robot operations, built before anything
moves, plus what each well should end up holding.

Steps and tips (tip rack 1, one column of tips per step):
  step 1          buffer into columns 2..blank, one tip set reused (buffer only)
  step 2          stock, source column 1 -> assay column 1
  step 3..        dilution c -> c+1, mixed; fresh tips each step (no carry-over)
  last step       also takes the extra transfer back out of the last point
"""
from __future__ import annotations

from dataclasses import dataclass

from .settings import Settings


@dataclass(frozen=True)
class Op:
    i: int                 # position in the run
    step: int              # 1-based; the tip column it uses
    kind: str              # pick_up | aspirate | dispense | discard
    source: str | None = None   # for liquid ops: trough | source | assay
    column: int | None = None   # plate column (source or assay plate)
    volume: float = 0.0
    mix: bool = False
    note: str = ""


def build_ops(s: Settings) -> list[Op]:
    ops: list[Op] = []

    def add(**kw):
        ops.append(Op(i=len(ops), **kw))

    # step 1: buffer
    add(step=1, kind="pick_up", note="tips for buffer")
    for col in range(2, s.blank_column + 1):
        add(step=1, kind="aspirate", source="trough", volume=s.final_uL, note="buffer")
        add(step=1, kind="dispense", source="assay", column=col, volume=s.final_uL,
            note=f"buffer into column {col}")
    add(step=1, kind="discard")

    # step 2: stock
    add(step=2, kind="pick_up", note="tips for stock")
    add(step=2, kind="aspirate", source="source", column=1, volume=s.stock_uL, note="stock")
    add(step=2, kind="dispense", source="assay", column=1, volume=s.stock_uL, note="stock into column 1")
    add(step=2, kind="discard")

    # steps 3..: the dilution series
    for col in range(1, s.points):
        step = col + 2
        add(step=step, kind="pick_up", note=f"tips for dilution {col}->{col + 1}")
        add(step=step, kind="aspirate", source="assay", column=col, volume=s.transfer_uL,
            note=f"from column {col}")
        add(step=step, kind="dispense", source="assay", column=col + 1, volume=s.transfer_uL,
            mix=True, note=f"into column {col + 1}, mixed")
        if col + 1 == s.points:   # the last point gave nothing on: take the extra back out
            add(step=step, kind="aspirate", source="assay", column=col + 1, volume=s.transfer_uL,
                note=f"excess out of column {col + 1}")
        add(step=step, kind="discard")
    return ops


def n_steps(s: Settings) -> int:
    return s.points + 1


def ops_touching(ops: list[Op]) -> dict[int, set[int]]:
    """Assay column -> the operations that add to it or take from it. A well is
    finished once every one of them has completed for its row. Operations, not
    whole steps: a draw that was confirmed before a stop still counts, so a
    well left at its planned volume is not written off with the rest of its step."""
    touch: dict[int, set[int]] = {}
    for op in ops:
        if op.source == "assay" and op.kind in ("aspirate", "dispense"):
            touch.setdefault(op.column, set()).add(op.i)
    return touch


def intended(s: Settings, stock_uM: float, column: int) -> float:
    """Concentration (uM) a well in this column should hold."""
    if column == s.blank_column:
        return 0.0
    return stock_uM / s.fold ** (column - 1)
