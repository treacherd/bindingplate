"""bindingplate: set up a binding-assay plate on a liquid handler, and survive failures.

  python -m bindingplate plan                       # list the operations
  python -m bindingplate check designs.csv          # arithmetic + dry run, robot untouched
  python -m bindingplate run designs.csv [--faults FILE] [--run-dir DIR]
  python -m bindingplate resume DIR [--faults FILE]
  python -m bindingplate report DIR
"""
from __future__ import annotations

import argparse
import asyncio
import sys
from datetime import datetime
from pathlib import Path

from . import check, report
from .faults import SimulatedCrash, load_faults
from .plan import build_ops
from .runner import Runner
from .settings import load_designs, load_settings


def _print_check(designs, s) -> bool:
    need, problems = check.requirements(designs, s)
    if need:
        print(f"Needs: {need['tips']} tips (+{need['spare_tips']} spares), "
              f"{need['buffer_uL'] / 1000:g} mL buffer, {need['stock_per_design_uL']:g} uL of each "
              f"stock; {s.points}-point {s.fold:g}-fold series, {need['transfer_uL']:g} uL transfers")
    if not problems:
        problems = asyncio.run(check.dry_run(designs, s))
    for p in problems:
        print(f"  PROBLEM  {p}")
    print("Check passed: dry run completed, every well as planned." if not problems
          else "Check failed: nothing was run.")
    return not problems


async def _finish(r: Runner) -> int:
    try:
        await r.run()
    except SimulatedCrash as e:
        await r.stop()
        print(f"\nSTOPPED: {e}.\nResume with:  python -m bindingplate resume {r.dir}")
        return 2
    await r.stop()
    path = report.write_csv(r)
    print("\n" + report.picture(r))
    c = report.counts(r)
    print(f"\n{c['ok']} ok, {c['invalid']} invalid, {c['skipped']} skipped. Report: {path}")
    return 0


async def _run(args) -> int:
    designs, s = load_designs(args.designs), load_settings(args.settings)
    run_dir = Path(args.run_dir or f"runs/{datetime.now():%Y-%m-%d_%H%M%S}")
    r = await Runner.start(run_dir, designs, s, load_faults(args.faults), quiet=not args.verbose)
    print(f"Run folder: {run_dir}")
    return await _finish(r)


async def _resume(args) -> int:
    r = await Runner.resume(args.run_dir, load_faults(args.faults), quiet=not args.verbose)
    print(f"Resuming {args.run_dir} at operation {r.state.next_op}")
    return await _finish(r)


async def _report(args) -> int:
    r = await Runner.resume(args.run_dir)     # loads the checkpoint; moves nothing
    print(report.picture(r))
    await r.stop()
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(prog="bindingplate", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("plan", help="list the operations")
    p.add_argument("--settings")
    p = sub.add_parser("check", help="arithmetic and a dry run; the robot is untouched")
    p.add_argument("designs")
    p.add_argument("--settings")
    p = sub.add_parser("run", help="check, then run")
    p.add_argument("designs")
    p.add_argument("--settings")
    p.add_argument("--faults", help="faults.toml: failures to inject")
    p.add_argument("--run-dir")
    p.add_argument("--verbose", action="store_true", help="print every robot command")
    p = sub.add_parser("resume", help="carry on after a stop")
    p.add_argument("run_dir")
    p.add_argument("--faults")
    p.add_argument("--verbose", action="store_true")
    p = sub.add_parser("report", help="the plate picture of a run")
    p.add_argument("run_dir")
    args = ap.parse_args()

    if args.cmd == "plan":
        for op in build_ops(load_settings(args.settings)):
            vol = f"{op.volume:g} uL" if op.volume else ""
            print(f"{op.i:4}  step {op.step:2}  {op.kind:9} {vol:9} {op.note}")
        return 0
    if args.cmd == "check":
        return 0 if _print_check(load_designs(args.designs), load_settings(args.settings)) else 1
    if args.cmd == "run":
        if not _print_check(load_designs(args.designs), load_settings(args.settings)):
            return 1
        return asyncio.run(_run(args))
    if args.cmd == "resume":
        return asyncio.run(_resume(args))
    return asyncio.run(_report(args))


if __name__ == "__main__":
    sys.exit(main())
