"""Shared test helpers: run the protocol on the simulated robot, no network,
no hardware, each run in its own temporary folder."""
from __future__ import annotations

import json
import tempfile
from collections import Counter
from pathlib import Path

from bindingplate.faults import Fault, SimulatedCrash
from bindingplate.report import counts, wells
from bindingplate.runner import Runner
from bindingplate.settings import Design, Settings

ROWS8 = "ABCDEFGH"


def designs(n: int = 8, volume: float = 200.0, stock: float = 10.0) -> list[Design]:
    return [Design(ROWS8[i], f"design-{i + 1}", stock, volume) for i in range(n)]


async def run(faults: list[Fault] | None = None, ds=None, settings=None, run_dir=None):
    """Start and finish a run; returns the Runner (still open for inspection)."""
    ds = ds if ds is not None else designs()
    settings = settings or Settings()
    run_dir = run_dir or Path(tempfile.mkdtemp()) / "run"
    r = await Runner.start(run_dir, ds, settings, faults)
    await r.run()
    return r


async def crash_and_resume(op_index: int, when: str = "during", ds=None, settings=None):
    """Run until the program stops at one operation, then resume it to the end,
    as a person would after a crash. Returns the resumed Runner."""
    ds = ds if ds is not None else designs()
    settings = settings or Settings()
    run_dir = Path(tempfile.mkdtemp()) / "run"
    r = await Runner.start(run_dir, ds, settings,
                           [Fault("crash", op=op_index, when=when)])
    try:
        await r.run()
        raise AssertionError(f"operation {op_index} did not stop the run")
    except SimulatedCrash:
        pass
    finally:
        await r.stop()
    # a new process, with only the files on disk to go on
    again = await Runner.resume(run_dir)
    await again.run()
    return again


def dispense_log(r: Runner) -> Counter:
    """How many times the robot physically dispensed into each assay well.
    Planned: 1 for column 1 (stock) and the blank (buffer), 2 for the middle
    columns (buffer, then the dilution transfer)."""
    path = Path(r.dir) / "robot_log.jsonl"
    c: Counter = Counter()
    if path.exists():
        for line in path.read_text().splitlines():
            e = json.loads(line)
            if e["kind"] == "dispense" and e["resource"].startswith("assay_well_"):
                c[e["resource"].removeprefix("assay_well_")] += 1
    return c


def planned_dispenses(r: Runner) -> Counter:
    """How many dispenses the plan has for each column."""
    c: Counter = Counter()
    for op in r.ops:
        if op.kind == "dispense" and op.source == "assay":
            c[op.column] += 1
    return c


def over_dispensed(r: Runner) -> dict[str, int]:
    """Wells the robot dispensed into MORE often than the plan says: the thing
    recovery must never do, because the volume would be wrong."""
    planned = planned_dispenses(r)
    bad = {}
    for well, n in dispense_log(r).items():
        column = int(well[1:])
        if n > planned[column]:
            bad[well] = n
    return bad


def volumes(r: Runner) -> dict[str, float]:
    return {w["well"]: float(w["volume_uL"]) for w in wells(r)}


def status(r: Runner) -> dict[str, str]:
    return {w["well"]: w["status"] for w in wells(r)}


__all__ = ["designs", "run", "crash_and_resume", "dispense_log", "planned_dispenses", "over_dispensed",
           "volumes", "status", "counts",
           "Fault", "Settings", "ROWS8"]
