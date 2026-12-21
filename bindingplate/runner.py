"""Runs the plan on the robot: error recovery, a journal, checkpoints, resume.

Recovery rules (DESIGN.md, "Error recovery"):
  tip pickup fails   -> retry that channel with spare tips, then stop its row
  aspirate fails     -> the liquid is still in the well: fresh tip, retry, then stop
  dispense fails     -> how much arrived is unknown: never retry into that well;
                        mark it invalid and stop its row
  the program stops  -> resume from the last checkpoint; an operation that had
                        started but was never confirmed is settled by what it was:
                        tips are checked with the robot's tip sensors and redone,
                        an unconfirmed dispense makes its wells invalid, never
                        dispensed into again

A stopped row costs only that design: the other rows carry on.

Files in the run folder:
  inputs.json        the designs and settings, so a resume runs the same plan
  state.json         the checkpoint: robot model (every tip and volume) + run state,
                     written atomically after every confirmed operation
  journal.jsonl      every operation started and confirmed, every fault, every recovery
  robot_log.jsonl    what the simulated robot physically did, channel by channel
"""
from __future__ import annotations

import json
import os
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

from pylabrobot.liquid_handling.errors import ChannelizedError
from pylabrobot.liquid_handling.standard import Mix
from pylabrobot.resources import set_tip_tracking, set_volume_tracking

from . import deck
from .faults import Fault, FaultyBackend
from .plan import Op, build_ops
from .settings import ROWS, Design, Settings


def _channels_as_numbers(head: dict) -> dict:
    """JSON writes the channel numbers as text ("0"); the liquid handler keys
    its head state by number. Put them back as it was saved."""
    out = dict(head)
    for key in ("head_state", "head96_state", "arm_state"):
        if isinstance(out.get(key), dict):
            out[key] = {int(ch): v for ch, v in out[key].items()}
    return out


@dataclass
class RunState:
    next_op: int = 0
    stopped: dict[str, str] = field(default_factory=dict)     # row -> why
    invalid: dict[str, str] = field(default_factory=dict)     # well -> why
    done_ops: dict[str, list[int]] = field(default_factory=dict)   # row -> operations completed
    spare_next: int = 0
    finished: bool = False


class Runner:
    def __init__(self, run_dir: Path, designs: list[Design], settings: Settings,
                 backend: FaultyBackend):
        self.dir = Path(run_dir)
        self.designs = designs
        self.s = settings
        self.backend = backend
        self.ops = build_ops(settings)
        self.state = RunState(done_ops={d.row: [] for d in designs})
        self.lh, self.lab = deck.build(backend)

    # ------------------------------------------------------------ starting
    @classmethod
    async def start(cls, run_dir, designs, settings, faults: list[Fault] | None = None,
                    quiet: bool = True) -> "Runner":
        run_dir = Path(run_dir)
        if (run_dir / "state.json").exists():
            raise FileExistsError(f"{run_dir} already holds a run: resume it, or choose another folder")
        run_dir.mkdir(parents=True, exist_ok=True)
        (run_dir / "inputs.json").write_text(json.dumps(
            {"designs": [asdict(d) for d in designs], "settings": settings.to_dict()}, indent=1))
        r = cls(run_dir, designs, settings,
                FaultyBackend(faults, robot_log=run_dir / "robot_log.jsonl", quiet=quiet))
        await r._connect()
        # the starting liquids: what the scientist loaded
        r.lab.trough.tracker.set_volume(settings.trough_uL)
        for d in designs:
            r.lab.source.get_well(f"{d.row}1").tracker.set_volume(d.volume_uL)
        r._save()
        r._journal("run started", designs=[d.design_id for d in designs])
        return r

    @classmethod
    async def resume(cls, run_dir, faults: list[Fault] | None = None,
                     quiet: bool = True) -> "Runner":
        run_dir = Path(run_dir)
        inputs = json.loads((run_dir / "inputs.json").read_text())
        designs = [Design(**d) for d in inputs["designs"]]
        r = cls(run_dir, designs, Settings(**inputs["settings"]),
                FaultyBackend(faults, robot_log=run_dir / "robot_log.jsonl", quiet=quiet))
        await r._connect()
        saved = json.loads((run_dir / "state.json").read_text())
        r.state = RunState(**saved["run"])
        r.lh.deck.load_all_state(saved["deck"])
        r.lh.load_state(_channels_as_numbers(saved["head"]))
        r._journal("resumed", at_op=r.state.next_op)
        await r._settle_unconfirmed()
        return r

    async def _connect(self) -> None:
        set_tip_tracking(True)
        set_volume_tracking(True)
        await self.lh.setup()

    async def stop(self) -> None:
        await self.lh.stop()

    # ------------------------------------------------------------ the run
    async def run(self) -> None:
        while self.state.next_op < len(self.ops):
            op = self.ops[self.state.next_op]
            self.backend.before_op(op.i, op.step, "before")   # a clean stop lands here
            self._journal("start", op=op.i, step=op.step, kind=op.kind, note=op.note)
            self.backend.before_op(op.i, op.step, "during")   # an interrupted one here
            await self._do(op)
            # Rows that are still going have had this operation done to them.
            # A row stopped inside _do is already out, so it never counts.
            for row in self.active_rows():
                self.state.done_ops[row].append(op.i)
            self.state.next_op += 1
            self._save()                                      # the checkpoint confirms it
            self._journal("done", op=op.i)
        self.state.finished = True
        self._save()
        self._journal("run finished", stopped_rows=self.state.stopped)

    def active_rows(self) -> list[str]:
        return [d.row for d in self.designs if d.row not in self.state.stopped]

    async def _do(self, op: Op) -> None:
        rows = self.active_rows()
        if not rows:
            return
        if op.kind == "pick_up":
            await self._pick_up(op, rows)
        elif op.kind == "aspirate":
            await self._aspirate(op, rows)
        elif op.kind == "dispense":
            await self._dispense(op, rows)
        elif op.kind == "discard":
            await self._discard(rows)

    # ------------------------------------------------------------ operations
    def _container(self, op: Op, row: str):
        if op.source == "trough":
            return self.lab.trough
        plate = self.lab.source if op.source == "source" else self.lab.assay
        return plate.get_well(f"{row}{op.column}")

    async def _pick_up(self, op: Op, rows: list[str]) -> None:
        spots = [self.lab.tips.get_item(f"{row}{op.step}") for row in rows]
        try:
            await self.lh.pick_up_tips(spots, use_channels=[ROWS.index(r) for r in rows])
        except ChannelizedError as e:
            for ch in sorted(e.errors):
                self._journal("fault", op=op.i, row=ROWS[ch], error=str(e.errors[ch]))
                await self._spare_tip(op, ch)

    async def _spare_tip(self, op: Op, ch: int) -> bool:
        """Mount a spare tip on one channel; stop its row if none will go on."""
        spares = self.lab.spares.get_all_items()
        for _ in range(self.s.tip_retries):
            if self.state.spare_next >= len(spares):
                break
            spot = spares[self.state.spare_next]
            self.state.spare_next += 1
            try:
                await self.lh.pick_up_tips([spot], use_channels=[ch])
                self._journal("recovered", op=op.i, row=ROWS[ch], how=f"spare tip {spot.name}")
                return True
            except ChannelizedError as e:
                self._journal("fault", op=op.i, row=ROWS[ch], error=str(e.errors.get(ch)))
        await self._stop_row(ROWS[ch], f"step {op.step}: no tip would go on after "
                                       f"{self.s.tip_retries} spare tip(s)")
        return False

    async def _aspirate(self, op: Op, rows: list[str]) -> None:
        chs = [ROWS.index(r) for r in rows]
        try:
            await self.lh.aspirate([self._container(op, r) for r in rows],
                                   vols=[op.volume] * len(rows), use_channels=chs)
        except ChannelizedError as e:
            for ch in sorted(e.errors):
                row = ROWS[ch]
                self._journal("fault", op=op.i, row=row, error=str(e.errors[ch]))
                # The liquid never left the well, so it is safe to try again,
                # with a fresh tip in case the old one is blocked.
                for _ in range(self.s.aspirate_retries):
                    await self.lh.discard_tips(use_channels=[ch])
                    if not await self._spare_tip(op, ch):
                        break       # its row is stopped
                    try:
                        await self.lh.aspirate([self._container(op, row)], vols=[op.volume],
                                               use_channels=[ch])
                        self._journal("recovered", op=op.i, row=row, how="aspirated with a fresh tip")
                        break
                    except ChannelizedError as e2:
                        self._journal("fault", op=op.i, row=row, error=str(e2.errors.get(ch)))
                else:
                    await self._stop_row(row, f"step {op.step}: aspirate failed "
                                              f"{self.s.aspirate_retries + 1} times ({op.note})")

    async def _dispense(self, op: Op, rows: list[str]) -> None:
        chs = [ROWS.index(r) for r in rows]
        mix = ([Mix(volume=self.s.mix_uL, repetitions=self.s.mix_repetitions,
                    flow_rate=self.s.mix_flow_rate)] * len(rows) if op.mix else None)
        try:
            await self.lh.dispense([self._container(op, r) for r in rows],
                                   vols=[op.volume] * len(rows), use_channels=chs, mix=mix)
        except ChannelizedError as e:
            for ch in sorted(e.errors):
                row = ROWS[ch]
                well = f"{row}{op.column}"
                self._journal("fault", op=op.i, row=row, error=str(e.errors[ch]))
                # Some, all or none of the liquid may have reached the well. Trying
                # again could double it, so the well is written off instead.
                self.state.invalid[well] = f"step {op.step}: dispense failed, volume unknown"
                await self._stop_row(row, f"step {op.step}: dispense into {well} failed")

    async def _discard(self, rows: list[str]) -> None:
        chs = [ROWS.index(r) for r in rows if self.lh.head[ROWS.index(r)].has_tip]
        if chs:
            await self.lh.discard_tips(use_channels=chs)

    async def _stop_row(self, row: str, why: str) -> None:
        self.state.stopped[row] = why
        self._journal("row stopped", row=row, why=why)
        ch = ROWS.index(row)
        if self.lh.head[ch].has_tip:        # whatever it holds goes with it
            await self.lh.discard_tips(use_channels=[ch])

    # ------------------------------------------------------------ resume
    def _unconfirmed(self) -> int | None:
        """The operation that was started but never confirmed by a checkpoint."""
        last_start = None
        path = self.dir / "journal.jsonl"
        if path.exists():
            for line in path.read_text().splitlines():
                e = json.loads(line)
                if e["event"] == "start":
                    last_start = e["op"]
        return last_start if last_start == self.state.next_op else None

    async def _clear_tips(self) -> None:
        """Ask the robot's tip sensors which channels hold a tip, and discard
        them: after a stop the program can't trust its own memory of that."""
        present = await self.backend.request_tip_presence()
        chs = [ROWS.index(r) for r in self.active_rows() if present[ROWS.index(r)]]
        if chs:
            await self.lh.discard_tips(use_channels=chs)

    async def _settle_pending_draw(self) -> None:
        """A stop can land between a draw and the dispense that follows it, with
        the liquid still in the tips. Tips are not trusted across a stop, so they
        are discarded and that liquid is gone. Buffer can simply be drawn again;
        liquid taken from a plate well cannot, because the well has already given
        it up, so the well it was heading for is written off."""
        if self.state.next_op >= len(self.ops):
            return
        op = self.ops[self.state.next_op]
        if op.kind != "dispense":
            return
        draw = next(o for o in reversed(self.ops[:self.state.next_op]) if o.kind == "aspirate")
        self._journal("tips held liquid at the stop", op=op.i, drawn_at=draw.i)
        await self._clear_tips()
        rows = self.active_rows()
        for row in rows:
            await self._spare_tip(op, ROWS.index(row))
        if draw.source == "trough":
            self.state.next_op = draw.i      # draw the buffer again
            self._journal("rewound", to_op=draw.i, why="buffer can be drawn again")
        else:
            for row in rows:
                well = f"{row}{op.column}"
                self.state.invalid[well] = (f"step {op.step}: the run stopped holding this "
                                            f"well's liquid; it never arrived")
                await self._stop_row(row, f"step {op.step}: stopped between the draw and "
                                          f"{op.note}")
        self._save()

    async def _settle_unconfirmed(self) -> None:
        i = self._unconfirmed()
        if i is None:
            await self._settle_pending_draw()   # stopped between operations
            return
        op = self.ops[i]
        rows = self.active_rows()
        self._journal("unconfirmed", op=i, kind=op.kind, note=op.note)
        if op.kind in ("pick_up", "discard"):
            # No liquid moved: settle the tips by sensor, then do it again.
            await self._clear_tips()
            if op.kind == "discard":
                self._confirm(op)
            else:
                pass     # the run loop picks up the tips again
        elif op.kind == "aspirate" and op.source != "assay":
            # Drawn from the trough or the stock: no assay well is affected.
            # Fresh tips, then the run loop draws again.
            await self._clear_tips()
            for row in rows:
                await self._spare_tip(op, ROWS.index(row))
        else:
            # A dispense, or a draw from an assay well: those wells' volumes are
            # unknown. Write them off; never touch them again.
            for row in rows:
                well = f"{row}{op.column}"
                self.state.invalid[well] = (f"step {op.step}: interrupted while "
                                            f"{'dispensing into' if op.kind == 'dispense' else 'drawing from'}"
                                            f" it, volume unknown")
                await self._stop_row(row, f"step {op.step}: run stopped during {op.note}")
            self.state.next_op += 1
        self._save()

    def _confirm(self, op: Op) -> None:
        """Settle an operation the resume decided needs no repeating."""
        for row in self.active_rows():
            self.state.done_ops[row].append(op.i)
        self.state.next_op += 1

    # ------------------------------------------------------------ records
    def _save(self) -> None:
        data = {"run": asdict(self.state),
                "deck": self.lh.deck.serialize_all_state(),
                "head": self.lh.serialize_state()}
        tmp = self.dir / "state.json.tmp"
        tmp.write_text(json.dumps(data))
        os.replace(tmp, self.dir / "state.json")   # all or nothing, even if stopped mid-write

    def _journal(self, event: str, **detail) -> None:
        with open(self.dir / "journal.jsonl", "a") as f:
            f.write(json.dumps({"t": round(time.time(), 3), "event": event, **detail}) + "\n")
