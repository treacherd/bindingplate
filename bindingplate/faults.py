"""A simulated liquid handler that fails on cue, the way a real one does.

It is PyLabRobot's chatterbox backend (a robot that only reports what it would
do) plus a script of faults. A fault on a channel raises the same per-channel
ChannelizedError a Hamilton STAR raises, so PyLabRobot commits the channels
that worked and rolls back the ones that failed, exactly as with hardware.

It also keeps a log of what the "robot" physically did, channel by channel,
so tests can prove that no well was ever dispensed into twice.

faults.toml:
    [[fault]]
    kind = "aspirate"     # pick_up | aspirate | dispense
    step = 5
    channels = [2]        # 0 = row A ... 7 = row H
    times = 1             # consecutive failures before it works again

    [[fault]]
    kind = "crash"        # the controlling program stops
    op = 40               # at this operation (python -m bindingplate plan lists them)
    when = "during"       # "before": a clean stop between operations; "during": the
                          # operation had started, so what the robot did is unknown
"""
from __future__ import annotations

import contextlib
import io
import json
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from pylabrobot.liquid_handling.backends import LiquidHandlerChatterboxBackend
from pylabrobot.liquid_handling.errors import ChannelizedError
from pylabrobot.resources.errors import NoTipError, TooLittleLiquidError


class SimulatedCrash(Exception):
    """The controlling program stopped (crash, power cut, Ctrl-C)."""


class DispenseError(Exception):
    """A channel failed while dispensing: how much reached the well is unknown."""


@dataclass
class Fault:
    kind: str
    step: int | None = None
    channels: list[int] = field(default_factory=list)
    times: int = 1
    op: int | None = None
    when: str = "during"


def load_faults(path: str | Path | None) -> list[Fault]:
    if path is None:
        return []
    with open(path, "rb") as f:
        data = tomllib.load(f)
    return [Fault(**x) for x in data.get("fault", [])]


class FaultyBackend(LiquidHandlerChatterboxBackend):
    def __init__(self, faults: list[Fault] | None = None, robot_log: Path | None = None,
                 quiet: bool = True, num_channels: int = 8):
        super().__init__(num_channels=num_channels)
        self.faults = list(faults or [])
        self.robot_log = robot_log
        self.quiet = quiet
        self.step: int | None = None
        self._no_tip: set[int] = set()

    # -- the runner says where it is, so faults can be aimed at a step or op
    def before_op(self, op_index: int, step: int, when: str) -> None:
        """Called by the runner before (when="before") and after (when="during")
        it records an operation as started."""
        self.step = step
        for f in self.faults:
            if f.kind == "crash" and f.op == op_index and f.when == when and f.times > 0:
                f.times -= 1
                raise SimulatedCrash(f"simulated stop before operation {op_index}")

    def _failing(self, kind: str, use_channels: list[int]) -> set[int]:
        bad = set()
        for f in self.faults:
            if f.kind == kind and f.step == self.step and f.times > 0:
                hit = set(f.channels) & set(use_channels)
                if hit:
                    bad |= hit
                    f.times -= 1
        return bad

    def _say(self):
        return contextlib.redirect_stdout(io.StringIO()) if self.quiet else contextlib.nullcontext()

    def _log(self, kind: str, ops, use_channels) -> None:
        if not self.robot_log:
            return
        with open(self.robot_log, "a") as f:
            for op, ch in zip(ops, use_channels):
                f.write(json.dumps({"step": self.step, "kind": kind, "channel": ch,
                                    "resource": op.resource.name,
                                    "volume": getattr(op, "volume", None)}) + "\n")

    @staticmethod
    def _keep(ops, use_channels, bad):
        kept = [(o, c) for o, c in zip(ops, use_channels) if c not in bad]
        return [o for o, _ in kept], [c for _, c in kept]

    async def setup(self):
        with self._say():
            await super().setup()

    async def stop(self):
        with self._say():
            await super().stop()

    async def pick_up_tips(self, ops, use_channels, **kw):
        bad = self._failing("pick_up", use_channels)
        good_ops, good_ch = self._keep(ops, use_channels, bad)
        with self._say():
            await super().pick_up_tips(good_ops, good_ch, **kw)
        self._log("pick_up", good_ops, good_ch)
        if bad:
            self._no_tip = bad
            raise ChannelizedError({c: NoTipError("no tip picked up (simulated)") for c in bad})

    async def request_tip_presence(self):
        # what a real robot's tip sensors would say after a failed pickup
        present = await super().request_tip_presence()
        for c in self._no_tip:
            present[c] = False
        self._no_tip = set()
        return present

    async def drop_tips(self, ops, use_channels, **kw):
        with self._say():
            await super().drop_tips(ops, use_channels, **kw)
        self._log("drop", ops, use_channels)

    async def aspirate(self, ops, use_channels, **kw):
        bad = self._failing("aspirate", use_channels)
        good_ops, good_ch = self._keep(ops, use_channels, bad)
        with self._say():
            await super().aspirate(good_ops, good_ch, **kw)
        self._log("aspirate", good_ops, good_ch)
        if bad:
            raise ChannelizedError({c: TooLittleLiquidError("no liquid detected (simulated)")
                                    for c in bad})

    async def dispense(self, ops, use_channels, **kw):
        bad = self._failing("dispense", use_channels)
        good_ops, good_ch = self._keep(ops, use_channels, bad)
        with self._say():
            await super().dispense(good_ops, good_ch, **kw)
        self._log("dispense", good_ops, good_ch)
        if bad:
            raise ChannelizedError({c: DispenseError("dispense failed (simulated)") for c in bad})
