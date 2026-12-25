"""
LibreLane plugin: delay cells where the hold time can fail, and only there.

LibreLane asks every register for 0.25 ns of hold slack: its clock uncertainty, which stands for jitter. Hold compares one edge
of the clock with itself, so jitter cancels there. What can go wrong is that this edge does not reach two registers at
the same time. That makes two kinds of paths:

- from another register, from a pin, or into an SRAM: there are two clock pins, and the clock tree between them. These keep the
  0.25 ns, and an SRAM gets 0.1 ns more, because its timing model has not been compared with silicon;
- from a register back to itself (Q, a multiplexer, D): there is one clock pin. No skew can make it fail. 0.05 ns.

With four lanes and 1024 words of SRAM, 3353 of 3877 registers had less than the flow asked for before any repair (0.25 ns and 0.1 of
margin), 2550 of them only because of the path back to themselves. They got 7777 delay cells: a sixth of the area of all cells, in a
layout that the detailed router could hardly finish.

Project.HoldList    writes the registers with a short path from somewhere else to registers.txt. It runs twice: before the hold repair
                    after the clock tree, and before the one after global routing, when the wires are known better.
src/pnr.sdc, src/signoff.sdc    read these lists, and ask for 0.25 ns at those registers and for 0.05 ns at all others.
Project.HoldCheck   measures every kind of path in the finished layout, with the extracted wires. If one is too short, the flow fails, at
                    its end like with LibreLane's own checkers. It does not read the lists, so it finds a register that is missing there.

The "meta" block in src/config.json puts the steps in their places.
"""
import collections
import os

from librelane.common import TclUtils
from librelane.logging import info
from librelane.state import DesignFormat
from librelane.steps import DeferredStepError, Step
from librelane.steps.openroad import ResizerStep

HERE = os.path.dirname(os.path.abspath(__file__))
NEEDED = {"another register": 0.25, "the SRAM's inputs": 0.35, "pins": 0.25, "itself": 0.05}  # ns, without any uncertainty
SPARE = 0.15  # a register is listed if its slack is below the needed one plus this: routing took up to 0.15 ns off an estimate


def kind(start, end, macros):
    """Which kind of path goes from one pin to another? Pins of cells are named cell/pin, pins of the design have no slash."""
    a, slash_a, _ = start.rpartition("/")
    b, slash_b, _ = end.rpartition("/")
    if not slash_a or not slash_b:
        return "pins"
    return "the SRAM's inputs" if b in macros else "itself" if a == b else "another register"


def read_paths(lines, macros):
    """The worst path of every kind to every end, in every corner: {kind: {end: {corner: (slack, start)}}}."""
    worst = {k: collections.defaultdict(dict) for k in NEEDED}
    for line in lines:
        corner, slack, start, end = line.split()
        at = worst[kind(start, end, macros)][end]
        if corner not in at or float(slack) < at[corner][0]:
            at[corner] = (float(slack), start)
    return worst


def too_near(worst):
    """The registers that something else reaches with less slack than they need and SPARE: {register: (slack, start)}."""
    out = {}
    for k in ("another register", "pins"):
        for end, corners in worst[k].items():
            slack, start = min(corners.values())
            register, slash, _ = end.rpartition("/")
            if slash and slack < NEEDED[k] + SPARE and (register not in out or slack < out[register][0]):
                out[register] = (slack, start)
    return out


def table(worst, corners, limit):
    """The result as lines of text, the ends that have less than they need, and the numbers for the metrics."""
    lines, bad, numbers = [f"{'hold slack in ns, without uncertainty':40}{'needed':>8}" + "".join(f"{c:>22}" for c in corners)], [], {}
    for k, need in NEEDED.items():
        if k == "the SRAM's inputs" and not worst[k]:
            continue
        cells = []
        for c in corners:
            slack, end = min(((at[c][0], end) for end, at in worst[k].items() if c in at), default=(None, None))
            cells.append(f"{'> %.2f' % limit if slack is None else '%+.3f' % slack:>22}")
            if slack is not None:
                numbers[k, c] = slack
        lines.append(f"{'from ' if k in ('another register', 'itself') else 'from and to ' if k == 'pins' else 'to '}{k}".ljust(40) + f"{need:8.2f}" + "".join(cells))
        bad += [(at[c][0], need, c, at[c][1], end) for end, at in worst[k].items() for c in at if at[c][0] < need]
    return lines, sorted(bad), numbers


class PathStep(ResizerStep):
    """Lists the short paths; what is made of them is up to the two steps below."""

    inputs = [DesignFormat.ODB]
    outputs = []
    limit = NEEDED["another register"] + SPARE

    def get_script_path(self):
        return os.path.join(HERE, "hold_paths.tcl")

    def prepare_env(self, env, state):
        env = super().prepare_env(env, state)
        env["_SDC_IN"] = self.config["FALLBACK_SDC"]  # not our own constraints: they depend on the list
        return env

    def paths(self, state_in, spefs, **kwargs):
        """All paths below the limit, sorted by read_paths(); spefs: [corner, file, corner, file, ...] or nothing."""
        kwargs, env = self.extract_env(kwargs)
        corners = self.config["RSZ_CORNERS"] or self.config["STA_CORNERS"]
        self.macros = [i for m in (self.config["MACROS"] or {}).values() for i in m.instances]
        out = os.path.join(self.step_dir, "paths.txt")
        env |= {"HOLD_PATHS": out, "HOLD_LIMIT": str(self.limit), "HOLD_SPEFS": TclUtils.join(spefs),
                "HOLD_CORNERS": TclUtils.join(corners), "HOLD_MACROS": TclUtils.join(self.macros)}
        super().run(state_in, env=env, **kwargs)
        with open(out) as f:
            return corners, read_paths(f, set(self.macros))


@Step.factory.register()
class HoldList(PathStep):
    id = "Project.HoldList"
    name = "Registers That Another One Reaches Quickly"

    def run(self, state_in, **kwargs):
        _, worst = self.paths(state_in, [], **kwargs)
        near = too_near(worst)
        with open(os.path.join(self.step_dir, "registers.txt"), "w") as f:
            f.writelines(f"{r} {slack:.3f} {start}\n" for r, (slack, start) in sorted(near.items()))
        info(f"{len(near)} registers are reached from elsewhere with less than {NEEDED['another register'] + SPARE:.2f} ns of hold slack")
        return {}, {}


@Step.factory.register()
class HoldCheck(PathStep):
    id = "Project.HoldCheck"
    name = "Hold Slack by Kind of Path"

    def run(self, state_in, **kwargs):
        spef = state_in.get(DesignFormat.SPEF)
        corners = self.config["RSZ_CORNERS"] or self.config["STA_CORNERS"]
        spefs = [x for c in corners for x in (c, str(self.toolbox.filter_views(self.config, spef, c)[0]))] if spef else []
        corners, worst = self.paths(state_in, spefs, **kwargs)
        lines, bad, numbers = table(worst, corners, self.limit)
        for line in lines + [f"too short: {s:+.3f} ns of {need:.2f}, {c}, {a} -> {b}" for s, need, c, a, b in bad[:20]]:
            info(line)
        with open(os.path.join(self.step_dir, "hold.rpt"), "w") as f:
            f.write("\n".join(lines + [""] + [f"{s:+.3f} of {need:.2f}, {c}: {a} -> {b}" for s, need, c, a, b in bad]) + "\n\nevery input of the SRAM\n")
            for end, at in sorted(worst["the SRAM's inputs"].items()):
                f.write(f"{end:40}" + " " * 8 + "".join(f"{at[c][0]:+22.3f}" if c in at else " " * 22 for c in corners) + "\n")
        if bad:
            raise DeferredStepError(f"{len({b[-1] for b in bad})} registers or pins have too little hold slack, see hold.rpt")
        return {}, {f"project__hold__{k.replace(' ', '_').replace(chr(39), '')}__corner:{c}": v for (k, c), v in numbers.items()}

