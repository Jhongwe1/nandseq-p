#!/bin/bash
# P7, first half: a chip built without BUF (BUF_AW = 0) is v1.2, for every input sequence, but for the number that it
# reads in ID: 2.0 (docs/isa.md 10.1).
#
# The reference is the RTL frozen at tag v1.2-rc1. core_v12.sh comes first: the FIFOs are the tag's file, byte for
# byte, the lanes are proven equal to the tag's, and so is the core with that number in it. Then everything around the core
# (project.v, the host port, the data plane) is proven equivalent by Yosys. The core is cut out for that,
# its pins turned into ports: whatever it answers, both chips send it the same. (irq_flags and rx_heads are
# two outputs of the core that the tag does not have; without BUF nothing listens to them.)
#
#   cd formal && ./v12.sh          with OSS CAD Suite in the PATH; one or two minutes, most of it for the lanes
set -euo pipefail
cd "$(dirname "$0")"
TAG=v1.2-rc1
OUT=v12_equiv; rm -rf $OUT; mkdir $OUT
git rev-parse -q --verify "$TAG^{commit}" > /dev/null ||
	{ echo "no tag $TAG here: git fetch origin tag $TAG --no-tags"; exit 1; }
for f in project nandseq_host_spi nandseq_core nandseq_lane nandseq_fifo; do
	git show "$TAG:src/$f.v" > $OUT/$f.v
done
./core_v12.sh
CHIP="proc; flatten; expose -evert t:nandseq_core; memory_map; opt -full; async2sync; opt_clean"
cat > $OUT/equiv.ys <<YS
read_verilog -sv project.v nandseq_host_spi.v
read_verilog -sv -lib nandseq_core.v
hierarchy -top tt_um_jhongwe1_nandseq
$CHIP
rename -top gold
design -stash gold
read_verilog -sv ../../src/project.v ../../src/nandseq_host_spi.v ../../src/nandseq_dp.v ../../src/sram_bb.v
read_verilog -sv -lib ../../src/nandseq_core.v
hierarchy -top tt_um_jhongwe1_nandseq -chparam BUF_AW 0
$CHIP
delete -port */w:core.irq_flags */w:core.rx_heads
opt_clean
rename -top gate
design -stash gate
design -copy-from gold -as gold gold
design -copy-from gate -as gate gate
equiv_make gold gate equiv
hierarchy -top equiv
opt_clean
# The state register grew from 4 bits to 5. Yosys pairs registers of one name and one width, so this
# pair is named here; it is proven like the others.
cd equiv
equiv_add 1'b0,\host.state_q_gold \host.state_q_gate
cd ..
equiv_struct
equiv_simple -undef
equiv_induct -undef
equiv_status -assert
YS
(cd $OUT && yosys -q -l equiv.log equiv.ys) || { tail -5 $OUT/equiv.log; echo "NOT PROVEN, see formal/$OUT/equiv.log"; exit 1; }
grep -E "Of those cells|successfully proven" $OUT/equiv.log
