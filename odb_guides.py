# Add the guide that the detailed router forgets to add for itself (DRT-0218).
#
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
# router would have added without the Metal1: one row of the layer above, across the two gcells. No other guide is
# touched. It has nothing to do with how full the layout is: two neighboring pins and one such guide are enough.
#
# librelane_plugin_guides.py runs it right before OpenROAD.DetailedRouting. The rules are plain Python, tested in
# sw/tests/test_odb_guides.py; only main() needs OpenROAD.
import collections
import json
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

        nets, repaired, broken = 0, {}, []
        for net in reader.block.getNets():
            rects = guides_of(net)
            if not rects:
                continue
            nets += 1
            pins, name = pins_of(net), net.getName().replace("\\", "")
            added = repair(rects, pins, top)
            if added == []:
                continue
            for layer, x1, y1, x2, y2 in added or []:
                box = odb.Rect(x0 + x1 * dx, y0 + y1 * dy, die.xMax() if x2 == nx - 1 else x0 + (x2 + 1) * dx, die.yMax() if y2 == ny - 1 else y0 + (y2 + 1) * dy)
                odb.dbGuide_create(net, used[layer], used[layer], box, False)
            # again, from what the database has now
            if added and len(guides_of(net)) == len(rects) + len(added) and analyze(guides_of(net), pins, top)[0]:
                repaired[name] = [{"layer": used[n].getName(), "gcells": [x1, y1, x2, y2]} for n, x1, y1, x2, y2 in added]
            else:
                broken.append(name)
        with open(report, "w") as f:
            json.dump({"nets": nets, "repaired": repaired, "broken": broken}, f, indent=1)
        print(f"{nets} nets have guides; the detailed router would refuse {len(repaired) + len(broken)}")
        for name, added in repaired.items():
            print(f"  {name}: added " + ", ".join(f"{a['layer']} over gcells x {a['gcells'][0]}-{a['gcells'][2]}, y {a['gcells'][1]}-{a['gcells'][3]}" for a in added))
        if broken:
            sys.exit(f"cannot put the guides of {len(broken)} nets together: {' '.join(broken[:20])}")

    bridge_guides()


if __name__ == "__main__":
    main()
