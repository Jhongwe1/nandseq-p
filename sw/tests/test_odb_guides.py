# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""odb_guides.py: which nets would the detailed router refuse (DRT-0218), and does one guide more put them together? And do guides
that lead over a macro go around it?

Guides are (layer, x1, y1, x2, y2) in gcells; layer 0 is Metal1. The first two nets are real: each stopped a layout. So is the one
over the SRAM.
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


# net17646, four lanes and 1024 words, 2026-12-25: from x 169 to 222 in row 38, all of it over the SRAM from x 181 on
OVER_THE_SRAM = [(2, 229, 54, 233, 54), (1, 233, 54, 233, 54), (0, 233, 54, 233, 54), (1, 229, 54, 229, 60), (0, 228, 60, 228, 60),
                 (1, 228, 60, 228, 60), (2, 228, 60, 229, 60), (1, 229, 60, 229, 60), (0, 229, 60, 229, 60), (0, 147, 53, 147, 53),
                 (1, 147, 53, 147, 53), (2, 147, 53, 147, 53), (3, 147, 31, 147, 53), (2, 147, 31, 149, 31), (1, 149, 30, 149, 31),
                 (2, 149, 30, 168, 30), (3, 168, 30, 168, 34), (2, 168, 34, 169, 34), (3, 169, 34, 169, 38), (2, 169, 38, 222, 38),
                 (1, 222, 38, 222, 48), (2, 222, 48, 227, 48), (3, 227, 48, 227, 51), (2, 227, 51, 229, 51), (3, 229, 51, 229, 54)]
SRAM, SIZE = (181, 1, 238, 46), (239, 98)


def cells(guides):
    return {(layer, x, y) for layer, x1, y1, x2, y2 in guides for x in range(x1, x2 + 1) for y in range(y1, y2 + 1)}


def around(guides, macros, size, cost=lambda layer, x, y: 1, ends=None):
    """What the net has in the end: joined, off the macros, and nothing taken away elsewhere."""
    new = G.go_around(guides, ends or pins(guides), macros, size, TOP, cost)
    kept = G.cut(guides, macros)
    assert G.analyze(kept + new, ends or pins(guides), TOP)[0]
    over = {(x, y) for a1, b1, a2, b2 in macros for x in range(a1, a2 + 1) for y in range(b1, b2 + 1)}
    assert not over & {(x, y) for _, x, y in cells(kept + new)}
    assert cells(kept) == {c for c in cells(guides) if c[1:] not in over}
    return new


def test_the_net_over_the_sram():
    assert not refused(OVER_THE_SRAM)                    # the router takes it, and then cannot follow it
    new = around(OVER_THE_SRAM, [SRAM], SIZE)
    assert len(cells(new)) < 70                          # up along the edge and across: no longer than it was
    assert {layer for layer, *_ in new} <= {1, 2, 3}


# from the left of a macro to above it, through its corner
CORNER = [(0, 5, 5, 5, 5), (1, 5, 5, 5, 5), (2, 5, 5, 15, 5), (1, 15, 5, 15, 15), (0, 15, 15, 15, 15)]
MACRO = (10, 0, 20, 10)


def test_the_shortest_way_around_a_corner():
    new = around(CORNER, [MACRO], (30, 30))
    assert sum(max(x2 - x1, y2 - y1) for _, x1, y1, x2, y2 in new) == 6 + 6       # from (9, 5) up to row 11 and across to x 15


def test_a_full_column_is_avoided():
    new = around(CORNER, [MACRO], (30, 30), cost=lambda layer, x, y: 50 if x == 9 else 1)
    assert not [guide for guide in new if guide[0] in (1, 3) and guide[1] == 9]        # it crosses the column, but does not go up in it


def test_through_the_middle_and_over_two_macros():
    straight = [(0, 5, 5, 5, 5), (1, 5, 5, 5, 5), (2, 5, 5, 25, 5), (1, 25, 5, 25, 5), (0, 25, 5, 25, 5)]
    around(straight, [MACRO], (30, 30))
    around(straight, [(8, 0, 11, 10), (15, 3, 18, 29)], (30, 30))


def test_a_net_with_three_pins():
    three = CORNER + [(2, 15, 8, 25, 8), (1, 25, 8, 25, 8), (0, 25, 8, 25, 8)]            # it branches off over the macro
    around(three, [MACRO], (30, 30))


def test_no_way_around():
    assert G.go_around(CORNER, pins(CORNER), [(10, 0, 12, 29)], (30, 30), TOP, lambda *c: 1) is None


def test_a_net_that_does_not_touch_the_macro_is_left_alone():
    for guides in FOUR_LANES, DENSITY_64:
        assert G.cut(guides, [SRAM]) == guides


def test_only_the_part_over_the_macro_is_taken_away():
    assert G.outside((2, 5, 5, 15, 5), MACRO) == [(2, 5, 5, 9, 5)]
    assert G.outside((1, 15, 5, 15, 15), MACRO) == [(1, 15, 11, 15, 15)]
    assert sorted(G.outside((2, 5, 5, 25, 5), MACRO)) == [(2, 5, 5, 9, 5), (2, 21, 5, 25, 5)]
    assert G.outside((2, 12, 5, 18, 5), MACRO) == []
