"""
LibreLane plugin: a step right before the detailed router that repairs guides it could not follow: those that lead over a
macro, and those it would stop at with DRT-0218, "Guide is not connected to design for net ...". odb_guides.py says when that
happens and what the step does.

A layout that the router can take as it is goes on with the same database file: the step only looks.

The "meta" block in src/config.json puts the step in front of OpenROAD.DetailedRouting.
"""
import json
import os

from librelane.logging import info, warn
from librelane.state import DesignFormat
from librelane.steps import Step
from librelane.steps.common import routing_layer_variables
from librelane.steps.odb import OdbpyStep

HERE = os.path.dirname(os.path.abspath(__file__))


@Step.factory.register()
class BridgeGuides(OdbpyStep):
    id = "Project.BridgeGuides"
    name = "Guides That the Detailed Router Can Follow"
    outputs = [DesignFormat.ODB]
    config_vars = routing_layer_variables

    def get_script_path(self):
        return os.path.join(HERE, "odb_guides.py")

    def get_command(self):
        return super().get_command() + ["--lowest", self.config["RT_MIN_LAYER"], "--highest", self.config["RT_MAX_LAYER"],
                                        "--report", os.path.join(self.step_dir, "guides.json")]

    def run(self, state_in, **kwargs):
        views, metrics = super().run(state_in, **kwargs)
        with open(os.path.join(self.step_dir, "guides.json")) as f:
            report = json.load(f)
        if report["moved"]:
            info(f"{len(report['moved'])} nets went over a macro, where no wire can pass; their guides now lead around it")
        if report["repaired"]:
            warn(f"the detailed router would have stopped with DRT-0218; added a guide for {', '.join(report['repaired'])}")
        if report["moved"] or report["repaired"]:
            return views, metrics
        info(f"the guides of all {report['nets']} nets are in one piece; the database is not changed")
        os.remove(views[DesignFormat.ODB])
        return {}, metrics
