"""First contact with PyLabRobot: one transfer on a simulated liquid handler.

Run:  .venv/bin/python hello.py
"""
import asyncio

from pylabrobot.liquid_handling import LiquidHandler
from pylabrobot.liquid_handling.backends import LiquidHandlerChatterboxBackend
from pylabrobot.resources import (
    STARLetDeck,
    TIP_CAR_480_A00,
    PLT_CAR_L5AC_A00,
    hamilton_96_tiprack_1000uL_filter,
    cor_96_wellplate_360uL_Fb,
    hamilton_1_trough_200mL_Vb,
    set_tip_tracking,
    set_volume_tracking,
)

# 1. Tracking: PyLabRobot keeps a model of every tip and every well's volume,
#    and raises an error if the protocol does something physically impossible.
set_tip_tracking(True)
set_volume_tracking(True)


async def main():
    # 2. The deck: what the robot is, as a tree of resources.
    deck = STARLetDeck()

    tip_carrier = TIP_CAR_480_A00(name="tip_carrier")          # holds 5 tip racks
    tip_carrier[0] = tips = hamilton_96_tiprack_1000uL_filter(name="tips")
    deck.assign_child_resource(tip_carrier, rails=1)

    plate_carrier = PLT_CAR_L5AC_A00(name="plate_carrier")     # holds 5 plates
    plate_carrier[0] = plate = cor_96_wellplate_360uL_Fb(name="assay_plate")
    plate_carrier[1] = trough = hamilton_1_trough_200mL_Vb(name="buffer")
    deck.assign_child_resource(plate_carrier, rails=9)

    # 3. The machine: the same LiquidHandler code drives a real robot or a
    #    simulation; only the backend changes. The chatterbox prints each step.
    lh = LiquidHandler(backend=LiquidHandlerChatterboxBackend(num_channels=8), deck=deck)
    await lh.setup()

    # 4. Starting state: fill the trough with buffer (volume tracking needs it).
    trough.tracker.set_volume(100_000)   # 100 mL

    # 5. The protocol: 100 uL of buffer into well A1, with one fresh tip.
    await lh.pick_up_tips(tips["A1"])
    await lh.aspirate([trough], vols=[100])   # always a list: one entry per channel
    await lh.dispense(plate["A1"], vols=[100])
    await lh.drop_tips(tips["A1"])   # put the tip back where it came from

    print("\nA1 now holds", plate.get_well("A1").tracker.get_used_volume(), "uL")
    print("trough holds", trough.tracker.get_used_volume(), "uL")

    await lh.stop()


asyncio.run(main())
