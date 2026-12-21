"""The deck: a simulated Hamilton STARlet with everything the run needs."""
from __future__ import annotations

from dataclasses import dataclass

from pylabrobot.liquid_handling import LiquidHandler
from pylabrobot.liquid_handling.backends.backend import LiquidHandlerBackend
from pylabrobot.resources import (
    PLT_CAR_L5AC_A00,
    STARLetDeck,
    TIP_CAR_480_A00,
    Trough_CAR_4R200_A00,
    cor_96_wellplate_360uL_Fb,
    hamilton_1_trough_200mL_Vb,
    hamilton_96_tiprack_300uL,
)
from pylabrobot.resources.plate import Plate
from pylabrobot.resources.tip_rack import TipRack
from pylabrobot.resources.trough import Trough


@dataclass
class Labware:
    tips: TipRack      # one column of tips per step
    spares: TipRack    # for retries
    source: Plate      # design stocks in column 1
    assay: Plate       # the plate being prepared
    trough: Trough     # buffer


def build(backend: LiquidHandlerBackend) -> tuple[LiquidHandler, Labware]:
    deck = STARLetDeck()

    tip_carrier = TIP_CAR_480_A00(name="tip_carrier")
    tip_carrier[0] = tips = hamilton_96_tiprack_300uL(name="tips")
    tip_carrier[1] = spares = hamilton_96_tiprack_300uL(name="spare_tips")
    deck.assign_child_resource(tip_carrier, rails=1)

    plate_carrier = PLT_CAR_L5AC_A00(name="plate_carrier")
    plate_carrier[0] = source = cor_96_wellplate_360uL_Fb(name="source")
    plate_carrier[1] = assay = cor_96_wellplate_360uL_Fb(name="assay")
    deck.assign_child_resource(plate_carrier, rails=8)

    trough_carrier = Trough_CAR_4R200_A00(name="trough_carrier")
    trough_carrier[0] = trough = hamilton_1_trough_200mL_Vb(name="buffer")
    deck.assign_child_resource(trough_carrier, rails=15)

    lh = LiquidHandler(backend=backend, deck=deck)
    return lh, Labware(tips, spares, source, assay, trough)
