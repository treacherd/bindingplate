"""What each well holds, and whether to trust it.

ok       every step that touches the well completed, and it holds the planned volume
invalid  its volume is unknown or wrong (a failed or interrupted dispense, a mismatch)
skipped  its row stopped before the well was finished: leave it out of the analysis
"""
from __future__ import annotations

import csv
from pathlib import Path

from .plan import intended, ops_touching
from .settings import ROWS

MARK = {"ok": "o", "invalid": "X", "skipped": "-"}


def wells(runner) -> list[dict]:
    s, st = runner.s, runner.state
    touch = ops_touching(runner.ops)
    touch[s.blank_column] = touch.get(s.blank_column, set())
    out = []
    for d in runner.designs:
        done = set(st.done_ops.get(d.row, []))
        for col in range(1, s.blank_column + 1):
            name = f"{d.row}{col}"
            vol = runner.lab.assay.get_well(name).tracker.get_used_volume()
            if name in st.invalid:
                status, why = "invalid", st.invalid[name]
            elif touch[col] <= done:
                if abs(vol - s.final_uL) > 0.01:
                    status, why = "invalid", f"holds {vol:g} uL, planned {s.final_uL:g}"
                else:
                    status, why = "ok", ""
            else:
                status = "skipped"
                why = st.stopped.get(d.row, "run not finished")
            out.append({"well": name, "design_id": d.design_id,
                        "role": "blank" if col == s.blank_column else f"point {col}",
                        "intended_uM": f"{intended(s, d.stock_uM, col):.6g}",
                        "volume_uL": f"{vol:g}", "status": status, "why": why})
    return out


def write_csv(runner, path: Path | None = None) -> Path:
    path = path or runner.dir / "run_report.csv"
    rows = wells(runner)
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    return path


def picture(runner) -> str:
    """The plate at a glance: o ok, X invalid, - skipped."""
    s = runner.s
    by_well = {w["well"]: w for w in wells(runner)}
    cols = range(1, s.blank_column + 1)
    lines = ["    " + "".join(f"{c:>3}" for c in cols)]
    for d in runner.designs:
        marks = "".join(f"{MARK[by_well[f'{d.row}{c}']['status']]:>3}" for c in cols)
        lines.append(f"  {d.row} {marks}   {d.design_id}")
    lines.append("    o ok   X invalid   - skipped")
    for row, why in runner.state.stopped.items():
        lines.append(f"  row {row} stopped: {why}")
    return "\n".join(lines)


def counts(runner) -> dict[str, int]:
    c = {"ok": 0, "invalid": 0, "skipped": 0}
    for w in wells(runner):
        c[w["status"]] += 1
    return c


__all__ = ["wells", "write_csv", "picture", "counts", "ROWS"]
