# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""odb_guides.py: which nets would the detailed router refuse (DRT-0218), and does one guide more put them together?

Guides are (layer, x1, y1, x2, y2) in gcells; layer 0 is Metal1. The first two nets are real: each stopped a layout.
"""
import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location("odb_guides", Path(__file__).resolve().parents[2] / "odb_guides.py")
G = importlib.util.module_from_spec(spec)
spec.loader.exec_module(G)
TOP = 3          # Metal4

# core.dbg_state[1013], four lanes and 1024 words, 2026-12-25: two pins at x 110 and 111 in row 60, a third far left
FOUR_LANES = [(1, 110, 61, 111, 61), (1, 111, 60, 111, 61), (0, 111, 60, 111, 60), (0, 96, 67, 96, 67), (1, 96, 67, 96, 68),
              (2, 96, 68, 105, 68), (1, 105, 67, 105, 68), (2, 105, 67, 106, 67), (1, 106, 63, 106, 67), (2, 106, 63, 108, 63),
              (1, 108, 62, 108, 63), (2, 108, 62, 109, 62), (1, 109, 61, 109, 62), (2, 109, 61, 110, 61), (1, 110, 60, 110, 61),
              (0, 110, 60, 110, 60)]
# the end of net16074, three lanes at density 64, 2026-12-25: two pins at x 178 and 179 in row 75
DENSITY_64 = [(1, 178, 74, 179, 74), (1, 179, 74, 179, 75), (0, 179, 75, 179, 75), (3, 178, 35, 178, 75), (2, 178, 74, 178, 75),
              (1, 178, 74, 178, 75), (0, 178, 75, 178, 75)]


def pins(guides):
    """A pin in every gcell with a guide on Metal1."""
    return [{(0, x, y)} for layer, x, y, _, _ in guides if layer == 0]


def refused(guides):
    return not G.analyze(guides, pins(guides), TOP)[0]


def test_the_two_nets_that_stopped_a_layout():
    for guides, bridge in ((FOUR_LANES, (2, 110, 60, 111, 60)), (DENSITY_64, (2, 178, 74, 179, 74))):
        assert refused(guides)
        assert G.repair(guides, pins(guides), TOP) == [bridge]
        assert not refused(guides + [bridge])


def two_pins(x1, x2, guide_row=5, pin_row=5):
    """Two pins in one row, a column of Metal2 on each, and one guide on Metal2 across them."""
    return [(0, x1, pin_row, x1, pin_row), (0, x2, pin_row, x2, pin_row), (1, x1, pin_row, x1, guide_row),
            (1, x2, pin_row, x2, guide_row), (1, x1, guide_row, x2, guide_row)]


def test_only_pins_that_are_neighbors_fool_the_router():
    assert refused(two_pins(4, 5))
    assert refused(two_pins(4, 5, guide_row=9))          # the same row for the pins, the guide further up
    assert not refused(two_pins(4, 6))                   # Metal1 at 4 and 6 is no bridge: the router adds its own
    apart = [(0, 4, 5, 4, 5), (0, 5, 6, 5, 6), (1, 4, 5, 5, 6)]
    assert not refused(apart)                            # neighbors, but not in one row


def test_a_bridge_on_metal3_is_enough_wherever_it_is():
    for row in (5, 7, 9):
        assert not refused(two_pins(4, 5, guide_row=9) + [(2, 4, row, 5, row)])
    assert refused(two_pins(4, 5, guide_row=9) + [(2, 4, 12, 5, 12)])        # past the end of the two columns


def test_a_net_that_is_fine_gets_nothing():
    fine = two_pins(4, 5) + [(2, 4, 5, 5, 5)]
    assert G.repair(fine, pins(fine), TOP) == []
    elsewhere = two_pins(4, 5)[:4] + [(1, 4, 5, 4, 8), (1, 5, 5, 5, 8), (2, 4, 8, 5, 8)]
    assert G.analyze(elsewhere, pins(elsewhere), TOP)[2]                     # fooled, but there is another way round
    assert G.repair(elsewhere, pins(elsewhere), TOP) == []


def test_the_other_layers_need_no_help():
    pin = [(0, 4, 5, 4, 5), (0, 9, 6, 9, 6), (1, 4, 5, 4, 5), (1, 9, 6, 9, 6)]
    assert not refused(pin + [(2, 4, 5, 9, 6)])                              # two rows of Metal3: a bridge on Metal2
    far = [(0, 4, 5, 4, 5), (0, 5, 20, 5, 20), (1, 4, 5, 4, 5), (2, 4, 5, 4, 5), (3, 4, 5, 5, 20), (2, 5, 20, 5, 20), (1, 5, 20, 5, 20)]
    assert not refused(far)                                                  # two columns of Metal4: a bridge on Metal3


def test_guides_that_touch_at_a_corner_are_joined():
    corner = [(0, 2, 5, 2, 5), (1, 2, 5, 2, 5), (2, 2, 5, 4, 5), (2, 5, 6, 8, 6), (1, 8, 6, 8, 6), (0, 8, 6, 8, 6)]
    assert not refused(corner)
    assert refused(corner[:3] + [(2, 6, 6, 8, 6)] + corner[4:])              # one gcell further away: nothing joins them


def test_what_cannot_be_repaired_is_said_so():
    torn = [(0, 1, 1, 1, 1), (1, 1, 1, 1, 1), (1, 9, 9, 9, 9), (0, 9, 9, 9, 9)]
    assert refused(torn) and G.repair(torn, pins(torn), TOP) is None


def test_a_pin_without_a_guide_does_not_count():
    fine = two_pins(4, 6)
    assert G.analyze(fine, pins(fine) + [{(0, 50, 50)}, set()], TOP)[0]
