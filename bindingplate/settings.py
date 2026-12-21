"""The run's inputs: the designs (one per plate row) and the assay settings."""
from __future__ import annotations

import csv
import tomllib
from dataclasses import asdict, dataclass, fields
from pathlib import Path

ROWS = "ABCDEFGH"   # plate row = pipetting channel: row A is channel 0, ... H is 7


@dataclass(frozen=True)
class Settings:
    points: int = 11              # dilution points: columns 1..points; the blank follows
    fold: float = 3.0             # each column is 1/fold of the one before
    final_uL: float = 100.0       # every well ends at this volume
    mix_repetitions: int = 3      # mixing after each dilution transfer
    mix_flow_rate: float = 100.0  # uL/s
    trough_uL: float = 50_000.0   # buffer loaded into the trough
    trough_dead_uL: float = 5_000.0   # what the trough can't give up (tips can't reach it)
    source_dead_uL: float = 20.0      # the same for each stock well
    tip_retries: int = 2          # spare tips tried after a failed pickup
    aspirate_retries: int = 1     # fresh-tip retries after a failed aspirate

    @property
    def transfer_uL(self) -> float:
        """Moved along the series: transfer into final_uL of buffer gives 1/fold."""
        return self.final_uL / (self.fold - 1)

    @property
    def stock_uL(self) -> float:
        """Stock put in column 1: it keeps final_uL after giving one transfer."""
        return self.final_uL + self.transfer_uL

    @property
    def blank_column(self) -> int:
        return self.points + 1

    @property
    def mix_uL(self) -> float:
        """Half the well's volume while mixing (final + transfer)."""
        return (self.final_uL + self.transfer_uL) / 2

    def to_dict(self) -> dict:
        return asdict(self)


def load_settings(path: str | Path | None) -> Settings:
    if path is None:
        return Settings()
    with open(path, "rb") as f:
        data = tomllib.load(f)
    known = {f.name for f in fields(Settings)}
    unknown = set(data) - known
    if unknown:
        raise ValueError(f"unknown settings: {', '.join(sorted(unknown))}")
    return Settings(**data)


@dataclass(frozen=True)
class Design:
    row: str          # A-H
    design_id: str
    stock_uM: float   # concentration of the stock
    volume_uL: float  # stock loaded in the source plate, column 1 of this row

    @property
    def channel(self) -> int:
        return ROWS.index(self.row)


def load_designs(path: str | Path) -> list[Design]:
    """Read designs.csv (row,design_id,stock_uM,volume_uL). Raises ValueError
    with every problem found, not just the first."""
    problems, designs, seen = [], [], set()
    with open(path, newline="") as f:
        reader = csv.DictReader(f)
        missing = {"row", "design_id", "stock_uM", "volume_uL"} - set(reader.fieldnames or [])
        if missing:
            raise ValueError(f"{path}: missing columns: {', '.join(sorted(missing))}")
        for n, line in enumerate(reader, start=2):
            row = (line["row"] or "").strip().upper()
            if row not in ROWS or len(row) != 1:
                problems.append(f"line {n}: row {row!r} is not one of A-H")
                continue
            if row in seen:
                problems.append(f"line {n}: row {row} is used twice")
                continue
            seen.add(row)
            try:
                stock, volume = float(line["stock_uM"]), float(line["volume_uL"])
            except ValueError:
                problems.append(f"line {n}: stock_uM and volume_uL must be numbers")
                continue
            if stock <= 0 or volume <= 0:
                problems.append(f"line {n}: stock_uM and volume_uL must be above zero")
                continue
            designs.append(Design(row, line["design_id"].strip(), stock, volume))
    if not designs and not problems:
        problems.append("no designs")
    if problems:
        raise ValueError("; ".join(problems))
    return sorted(designs, key=lambda d: d.row)
