# The database half of librelane_plugin_sram_irdrop.py, which says why: every instance of a macro in the given
# LEF files gets that file's view of it. The new masters keep the old names, so the analysis still finds the
# macro's power in its Liberty file.
import sys

import click
import odb
from reader import click_odb


@click.command()
@click.option("--lef", multiple=True)
@click_odb
def main(reader, lef):
    for path in lef:
        for new in odb.read_lef(reader.db, path).getMasters():
            old = [i for i in reader.block.getInsts() if i.getMaster().getName() == new.getName()]
            if not old:
                sys.exit(f"[ERROR] no instance of {new.getName()}")
            for inst in old:
                if not inst.swapMaster(new):
                    sys.exit(f"[ERROR] {inst.getName()}: the pins of {path} are not the macro's")
                print(f"[INFO] {inst.getName()}: {new.getName()} as in {path}")


if __name__ == "__main__":
    main()
