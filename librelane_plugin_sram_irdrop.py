"""
LibreLane plugin: the IR-drop report of a tile with IHP SRAMs in it.

An IHP SRAM has two supply pins, VDD! and VDDARRAY!, one above the other, and the tile's full-height VPWR
stripes cross the gap between them. The SRAM's LEF has a Metal4 obstruction in that gap; its GDS has no metal
there. The power-grid analysis in LibreLane 3.1.0 (OpenROAD 26.4) takes every obstruction for metal: it reports
each crossing as a short (PSM-0043), and OpenROAD.IRDropReport stops the flow (PSM-0069). Tiny Tapeout's own SRAM
example fails the same way: https://github.com/TinyTapeout/ttihp-cmos5l-sram-example/issues/1

Project.IRDropReport is OpenROAD.IRDropReport on a copy of the database in which the SRAM's obstruction on that
layer is the metal of its GDS that is not a pin. So the report still fails on a stripe that touches metal it
should not, and on one that is not connected. The copy never leaves the step's folder: routing, stream-out, LVS
and the precheck use the PDK's LEF and GDS as they are.

An analysis-only view of the macro is red-coffee-spirit's idea (issue 3 of the same repository). The "meta" block
in src/config.json puts this step in the place of the flow's own.
"""
import os

from librelane.logging import info
from librelane.state import DesignFormat
from librelane.steps import OpenROAD, Step
from librelane.steps.odb import OdbpyStep

HERE = os.path.dirname(os.path.abspath(__file__))
LAYER, GDS_LAYER = "Metal4", (50, 0)


def lef_as_in_gds(lef, gds, name):
    """The LEF's text with the metal of the GDS that is no pin as its only obstruction on LAYER, and that metal's
    area in um2."""
    import klayout.db as kdb

    layout = kdb.Layout()
    layout.read(gds)
    metal = kdb.Region(layout.cell(name).begin_shapes_rec(layout.layer(*GDS_LAYER))).merged()
    out, pins, part, layer = [], kdb.Region(), None, None
    for line in open(lef):
        w = line.split()
        if w[:1] in (["PIN"], ["OBS"]):
            part = w[0]
        elif w[:1] == ["LAYER"]:
            layer = w[1]
        elif layer == LAYER and w[:1] in (["RECT"], ["POLYGON"], ["PATH"], ["VIA"]):
            if w[0] != "RECT":
                raise ValueError(f"{name}: a {w[0]} on {LAYER} in the LEF is not handled")
            if part == "OBS":
                continue
            pins.insert(kdb.DBox(*map(float, w[1:5])).to_itype(layout.dbu))
        out.append(line)
    rest = metal - pins
    boxes = [p.bbox().to_dtype(layout.dbu) for p in rest.decompose_trapezoids_to_region().each()]
    at = next(i for i, line in enumerate(out) if line.split()[:1] == ["OBS"]) + 1
    out[at:at] = [f"    LAYER {LAYER} ;\n"] + [f"      RECT {b.left:.3f} {b.bottom:.3f} {b.right:.3f} {b.top:.3f} ;\n" for b in boxes] if boxes else []
    return "".join(out), rest.area() * layout.dbu**2


@Step.factory.register()
class SramMetalView(OdbpyStep):
    id = "Project.SramMetalView"
    name = f"The IHP SRAMs with the {LAYER} of their GDS"
    outputs = [DesignFormat.ODB]

    def get_script_path(self):
        return os.path.join(HERE, "odb_sram_view.py")

    def get_command(self):
        return super().get_command() + [a for lef in self.lefs for a in ("--lef", lef)]

    def run(self, state_in, **kwargs):
        self.lefs = []
        for name, macro in (self.config["MACROS"] or {}).items():
            if not name.startswith("RM_IHPSG13_"):
                continue
            text, metal = lef_as_in_gds(str(macro.lef[0]), str(macro.gds[0]), name)
            self.lefs.append(os.path.join(self.step_dir, name + ".lef"))
            with open(self.lefs[-1], "w") as f:
                f.write(text)
            info(f"{name}: {metal:.3f} um2 of {LAYER} in the GDS is not a pin; that is the obstruction for this report")
        return super().run(state_in, **kwargs)


@Step.factory.register()
class IRDropReport(OpenROAD.IRDropReport):
    id = "Project.IRDropReport"
    name = f"IR Drop Report, the SRAMs with the {LAYER} of their GDS"

    def run(self, state_in, **kwargs):
        view = SramMetalView(self.config, state_in)
        state = view.start(toolbox=self.toolbox, step_dir=os.path.join(self.step_dir, "sram-view"), _no_rule=True)
        return super().run(state, **kwargs)
