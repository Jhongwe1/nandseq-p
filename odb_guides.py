# Two repairs of the global router's guides, right before the detailed router reads them.
#
# 1. Guides over a macro (go_around). An IHP SRAM fills Metal1 to Metal3 itself, and over it Metal4 has the power stripes, so no
# wire of ours can pass. The global router knows, but it may overfill a gcell, and in a full layout the short way through a
# corner of the SRAM can look cheaper to it than the way around. The detailed router moves a wire by a few gcells at a time. It
# never gets a wire out that runs across the middle: 35 such nets kept 1400 violations through every iteration of one layout,
# while all others went from 6956 to 345. So these guides are cut off at the edge of the macro, and what that takes apart is joined by
# the cheapest way outside.
#
# 2. The guide that the detailed router forgets to add for itself (repair, DRT-0218).
# The global router can leave a guide on Metal2 that covers two gcells side by side. Metal2 runs up and down, so the
# detailed router (OpenROAD, src/drt/src/io/GuideProcessor.cpp) reads it as two columns and joins them by a bridge on
# a layer that runs across: Metal1 below or Metal3 above. It adds no bridge when there is one already, and it looks at
# Metal1 first. When the net has a pin in each of the two gcells, both have a guide on Metal1, and side by side those
# look like a bridge. They are not one. Metal1 is below the lowest routing layer, so the router cuts it into single
# gcells later on, and the two columns stay apart:
#
#   [ERROR DRT-0218] Guide is not connected to design for net core.dbg_state[1013]
#
# This script reads every net's guides by the router's own rules. Where a net falls apart, it adds the bridge that the
# router would have added without the Metal1: one row of the layer above, across the two gcells. It has nothing to do with how
# full the layout is: two neighboring pins and one such guide are enough.
#
# No other guide is touched. librelane_plugin_guides.py runs this right before OpenROAD.DetailedRouting. The rules are plain
# Python, tested in sw/tests/test_odb_guides.py; only main() needs OpenROAD.
import collections
import heapq
import json
import math
import sys

# Layers are counted from 0, the via-only layer below the lowest routing layer (Metal1). Even layers run across, so a
# track is a row of gcells and its number is y. Odd layers run up and down: a track is a column, x.


def turn(layer, a, b):
    """(track, place along it) for x, y, and x, y for (track, place along it)."""
    return (b, a) if layer % 2 == 0 else (a, b)


def read(rects):
    """A net's guides as {layer: {track: {places along the track}}}, from rectangles of gcells: (layer, x1, y1, x2, y2),
    both ends included."""
    guides = collections.defaultdict(lambda: collections.defaultdict(set))
    for layer, x1, y1, x2, y2 in rects:
        for x in range(x1, x2 + 1):
            for y in range(y1, y2 + 1):
                track, place = turn(layer, x, y)
                guides[layer][track].add(place)
    return guides


def runs(places):
    """A set of integers as ranges without a gap: (first, last). Neighbors join, as in the router's interval_set."""
    out = []
    for p in sorted(places):
        if out and p == out[-1][1] + 1:
            out[-1][1] = p
        else:
            out.append([p, p])
    return out


def neighbors(tracks):
    """The pairs of tracks that are next to each other."""
    return [(t - 1, t) for t in sorted(tracks) if t - 1 in tracks]


def join_corners(guides, top):
    """addTouchingGuidesBridges, first half: two guides of a layer that only touch at a corner. One of them gets a gcell
    more, so that they lie side by side, unless a guide on any layer is in one of the two other gcells of that corner."""
    def used(layer, track, place):
        x, y = turn(layer, track, place)
        return any(b in guides[m].get(a, ()) for m in range(top + 1) for a, b in [turn(m, x, y)])
    for layer in range(top, -1, -1):
        for one, two in neighbors(guides[layer]):
            for first2, last2 in runs(guides[layer][two]):
                for first1, last1 in runs(guides[layer][one]):
                    if last2 + 1 == first1 and not used(layer, two, first1) and not used(layer, one, last2):
                        guides[layer][two].add(first1)
                    elif last1 + 1 == first2 and not used(layer, one, first2) and not used(layer, two, last1):
                        guides[layer][one].add(first2)


def add_bridges(guides, top):
    """addTouchingGuidesBridges, second half: where guides of a layer lie side by side, they need a bridge on the layer
    below or above, and get one if there is none. Returns the places where the router takes guides on layer 0 for the
    bridge of two columns of layer 1: (y, x of the one column, x of the other)."""
    new, fooled = [], []
    for layer in range(top + 1):
        for one, two in neighbors(guides[layer]):
            for first, last in runs(guides[layer][one] & guides[layer][two]):
                def bridged(m):
                    return any({one, two} <= guides[m].get(t, set()) for t in range(first, last + 1))
                there = False
                if layer > 0:
                    at, there = layer - 1, bridged(layer - 1)
                    if there and layer == 1:
                        fooled.append((first, one, two))
                if layer < top and not there:
                    at, there = layer + 1, bridged(layer + 1)
                if not there:
                    new.append((at, first, one, two))
    for layer, track, one, two in new:
        guides[layer][track].update((one, two))
    return fooled


def pieces(guides):
    """{(layer, x, y): its piece} as the router connects them: along a track, but never on layer 0, and up and down
    where two layers have a guide in the same gcell."""
    piece = {}

    def find(c):
        while piece[c] != c:
            piece[c] = piece[piece[c]]
            c = piece[c]
        return c
    for layer in guides:
        for track, places in guides[layer].items():
            for place in places:
                c = (layer, *turn(layer, track, place))
                piece[c] = c
    for layer, x, y in list(piece):
        track, place = turn(layer, x, y)
        for c in [(layer + 1, x, y)] + ([(layer, *turn(layer, track, place + 1))] if layer > 0 else []):
            if c in piece:
                piece[find(c)] = find((layer, x, y))
    return {c: find(c) for c in piece}


def analyze(rects, pins, top):
    """What the router makes of a net's guides: (does one piece of them meet every pin, the pieces, where it is fooled).
    pins: for each pin the gcells (layer, x, y) that its shapes are in. The router covers a pin without a guide by
    itself; such a pin does not count here."""
    guides = read(rects)
    join_corners(guides, top)
    fooled = add_bridges(guides, top)
    piece = pieces(guides)
    met = [m for m in ({piece[c] for c in pin if c in piece} for pin in pins) if m]
    return not met or bool(set.intersection(*met)), piece, fooled


def repair(rects, pins, top):
    """The bridges that are missing, on layer 2, as rectangles like those of read(). None if they do not put the net
    together."""
    added = []
    whole, piece, fooled = analyze(rects, pins, top)
    for y, one, two in fooled:
        if not whole and piece[1, one, y] != piece[1, two, y]:
            added.append((2, one, y, two, y))
            whole, piece, _ = analyze(rects + added, pins, top)
    return added if whole else None


def outside(rect, macro):
    """What is left of a guide (layer, x1, y1, x2, y2) without the gcells of a macro (x1, y1, x2, y2)."""
    layer, x1, y1, x2, y2 = rect
    a1, b1, a2, b2 = macro
    if x2 < a1 or x1 > a2 or y2 < b1 or y1 > b2:
        return [rect]
    left, right = max(x1, a1), min(x2, a2)
    parts = [(x1, y1, a1 - 1, y2), (a2 + 1, y1, x2, y2), (left, y1, right, b1 - 1), (left, b2 + 1, right, y2)]
    return [(layer, *p) for p in parts if p[0] <= p[2] and p[1] <= p[3]]


def cut(rects, macros):
    """Guides without the gcells of all macros."""
    for macro in macros:
        rects = [part for rect in rects for part in outside(rect, macro)]
    return rects


def cheapest(starts, ends, macros, size, top, cost):
    """The cheapest way from one set of gcells (layer, x, y) to another that stays off the macros, or None. Even layers run
    across, odd ones up and down, layer 0 only leads up to layer 1. A change of layer costs as much as three gcells."""
    def free(x, y):
        return 0 <= x < size[0] and 0 <= y < size[1] and not any(a1 <= x <= a2 and b1 <= y <= b2 for a1, b1, a2, b2 in macros)
    heap, came, done = [(0, c, None) for c in sorted(starts)], {}, set()
    while heap:
        spent, c, before = heapq.heappop(heap)
        if c in done:
            continue
        done.add(c)
        came[c] = before
        if c in ends:
            way = [c]
            while came[way[-1]] is not None:
                way.append(came[way[-1]])
            return way[::-1]
        layer, x, y = c
        steps = [((layer + i, x, y), 3) for i in (-1, 1) if 1 <= layer + i <= top]
        if layer > 0:
            steps += [((layer, *turn(layer, turn(layer, x, y)[0], turn(layer, x, y)[1] + i)), 0) for i in (-1, 1)]
        for n, price in steps:
            if n not in done and free(n[1], n[2]):
                heapq.heappush(heap, (spent + (price or cost(*n)), n, c))
    return None


def go_around(rects, pins, macros, size, top, cost):
    """The new guides of a net that join what is left of it off the macros, or None if there is no way. cost(layer, x, y) is
    the price of one more gcell there, at least 1."""
    kept, new = cut(rects, macros), []
    for _ in pins + [None]:
        whole, piece, _ = analyze(kept + new, pins, top)
        if whole:
            return new
        met = [m for m in ({piece[c] for c in pin if c in piece} for pin in pins) if m]
        there = set().union(*(m for m in met if not m & met[0]))
        way = cheapest({c for c in piece if piece[c] in met[0]}, {c for c in piece if piece[c] in there}, macros, size, top, cost)
        if way is None:
            return None
        first = 0
        for i in range(1, len(way) + 1):       # one guide for every stretch on one layer
            if i == len(way) or way[i][0] != way[first][0]:
                (layer, xa, ya), (_, xb, yb) = way[first], way[i - 1]
                if layer > 0:
                    new.append((layer, min(xa, xb), min(ya, yb), max(xa, xb), max(ya, yb)))
                first = i
    return None


def main():
    import click
    import odb
    from reader import click_odb

    @click.command()
    @click.option("--lowest", required=True, help="The lowest routing layer (RT_MIN_LAYER)")
    @click.option("--highest", required=True, help="The highest routing layer (RT_MAX_LAYER)")
    @click.option("--report", required=True, help="JSON: the nets that were repaired")
    @click_odb
    def bridge_guides(reader, lowest, highest, report):
        routing = [layer for layer in sorted(reader.tech.getLayers(), key=lambda t: t.getNumber()) if layer.getRoutingLevel()]
        names = [layer.getName() for layer in routing]
        used = routing[names.index(lowest) - 1:names.index(highest) + 1]
        if [layer.getDirection() for layer in used] != ["HORIZONTAL", "VERTICAL"] * (len(used) // 2) + ["HORIZONTAL"] * (len(used) % 2):
            sys.exit(f"the layers from {used[0].getName()} do not run across and up by turns: this script is not for them")
        number, top = {layer.getName(): i for i, layer in enumerate(used)}, len(used) - 1
        grid, die = reader.block.getGCellGrid(), reader.block.getDieArea()
        if grid.getNumGridPatternsX() != 1 or grid.getNumGridPatternsY() != 1:
            sys.exit("a gcell grid with more than one pattern: this script is not for it")
        (x0, nx, dx), (y0, ny, dy) = grid.getGridPatternX(0), grid.getGridPatternY(0)

        def gcells(layer, box, inset):
            def at(v, first, count, step):
                return min(max((v - first) // step, 0), count - 1)
            return (number[layer.getName()], at(box.xMin() + inset, x0, nx, dx), at(box.yMin() + inset, y0, ny, dy),
                    at(box.xMax() - 1, x0, nx, dx), at(box.yMax() - 1, y0, ny, dy))

        def guides_of(net):
            return [gcells(g.getLayer(), g.getBox(), 0) for g in net.getGuides() if g.getLayer().getName() in number]

        def pins_of(net):
            shapes = [term.getGeometries() for term in net.getITerms()]
            shapes += [[(b.getTechLayer(), b) for pin in term.getBPins() for b in pin.getBoxes()] for term in net.getBTerms()]
            out = []
            for pin in shapes:
                cells = set()
                for layer, box in pin:
                    if layer.getName() in number:
                        n, x1, y1, x2, y2 = gcells(layer, box, 1)
                        cells.update((n, x, y) for x in range(x1, x2 + 1) for y in range(y1, y2 + 1))
                out.append(cells)
            return out

        def box_of(rect):
            _, x1, y1, x2, y2 = rect
            return odb.Rect(x0 + x1 * dx, y0 + y1 * dy, die.xMax() if x2 == nx - 1 else x0 + (x2 + 1) * dx, die.yMax() if y2 == ny - 1 else y0 + (y2 + 1) * dy)

        def covered(box):
            """The gcells that a macro covers by more than half in both directions."""
            return (math.ceil((box.xMin() - x0) / dx - 0.5), math.ceil((box.yMin() - y0) / dy - 0.5),
                    math.floor((box.xMax() - x0) / dx - 0.5), math.floor((box.yMax() - y0) / dy - 0.5))

        macros = {inst.getName(): covered(inst.getBBox()) for inst in reader.block.getInsts() if inst.getMaster().isBlock()}
        more = collections.Counter()

        def full(layer, x, y):
            """How full a gcell is, against what the global router may put there; more than 1 is an overflow."""
            return (grid.getUsage(used[layer], x, y) + more[layer, x, y]) / max(grid.getCapacity(used[layer], x, y), 1)

        def not_ours(net):
            """The macros that a net has no pin on. Only there it must not go."""
            own = {term.getInst().getName() for term in net.getITerms()}
            return [m for name, m in macros.items() if name not in own]

        def as_text(rects):
            return ", ".join(f"{used[n].getName()} x {x1}-{x2} y {y1}-{y2}" for n, x1, y1, x2, y2 in rects)

        nets, moved, repaired, broken = 0, {}, {}, []
        for net in reader.block.getNets():
            rects = guides_of(net)
            if not rects:
                continue
            nets += 1
            pins, name, away = pins_of(net), net.getName().replace("\\", ""), not_ours(net)
            if cut(rects, away) != rects:
                new = go_around(rects, pins, away, (nx, ny), top, lambda *c: 1 + 4 * max(0, full(*c) - 0.9))
                if new is None:
                    broken.append(name)
                    continue
                for guide in list(net.getGuides()):
                    if guide.getLayer().getName() in number:
                        rect, layer, via = gcells(guide.getLayer(), guide.getBox(), 0), guide.getLayer(), guide.getViaLayer()
                        if cut([rect], away) != [rect]:
                            jumper, at_pin = guide.isJumper(), guide.isConnectedToTerm()
                            odb.dbGuide.destroy(guide)
                            for part in cut([rect], away):
                                guide = odb.dbGuide_create(net, layer, via, box_of(part), False)
                                guide.setIsJumper(jumper)
                                guide.setIsConnectedToTerm(at_pin)
                for part in new:
                    odb.dbGuide_create(net, used[part[0]], used[part[0]], box_of(part), False)
                cells = [(part[0], x, y) for part in new for x in range(part[1], part[3] + 1) for y in range(part[2], part[4] + 1)]
                more.update(cells)
                rects = guides_of(net)
                moved[name] = {"guides": as_text(new), "gcells": len(cells), "fullest": round(max((full(*c) for c in cells), default=0), 2)}
            added = repair(rects, pins, top)
            for part in added or []:
                odb.dbGuide_create(net, used[part[0]], used[part[0]], box_of(part), False)
            if added:
                repaired[name] = as_text(added)
            if (added or name in moved or added is None) and not analyze(guides_of(net), pins, top)[0]:       # from what the database has now
                broken.append(name)
        over = [net.getName() for net in reader.block.getNets() if cut(guides_of(net), not_ours(net)) != guides_of(net)]
        with open(report, "w") as f:
            json.dump({"nets": nets, "macros": macros, "moved": moved, "repaired": repaired, "broken": broken, "over": over}, f, indent=1)
        print(f"{nets} nets have guides; {len(moved)} went over a macro, now {len(over)}; DRT-0218 would have stopped at {len(repaired)}")
        for name, m in moved.items():
            print(f"  {name}: " + (f"now around it, {m['gcells']} gcells, the fullest {100 * m['fullest']:.0f} %: {m['guides']}" if m["guides"] else "only cut off at its edge"))
        for name, guides in repaired.items():
            print(f"  {name}: added {guides}")
        if broken or over:
            sys.exit(f"cannot repair the guides of these nets: {' '.join((broken + over)[:20])}")

    bridge_guides()


if __name__ == "__main__":
    main()
