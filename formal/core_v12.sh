#!/bin/bash
# The core is the core of v1.2-rc1, cycle by cycle, for every input sequence, but for the number in ID.
#
# Two things changed in nandseq_core.v after that tag. The output pins moved behind flip-flops of their own
# (docs/isa.md 4, D13). That changes when a pin settles within a cycle, and must not change what it shows in
# any cycle. And ID reads 2.0 (docs/isa.md 10.1). So the tag's core gets the new number first, here, and this
# script stops if that changes anything but the one line. nandseq_fifo.v must be the tag's file, byte for byte, and
# nandseq_lane.v is proven to do the same as the tag's (lane_v12.py, which comes first). The lanes are cut out for the
# proof, their pins turned into ports: whatever they answer, both cores send them the same and show the same. The core has two more outputs now, irq_flags and rx_heads,
# for the data plane; the tag has nothing to compare them with.
#
#   cd formal && ./core_v12.sh          with OSS CAD Suite in the PATH; one or two minutes, most of it for the lanes
#
# core_v12_bugs.sh checks that this proof fails when it must. It gives it another file than ../src/nandseq_core.v.
set -euo pipefail
cd "$(dirname "$0")"
TAG=v1.2-rc1
CORE_V=${1:-$PWD/../src/nandseq_core.v}
OUT=${2:-core_v12}; rm -rf $OUT; mkdir $OUT
git rev-parse -q --verify "$TAG^{commit}" > /dev/null ||
	{ echo "no tag $TAG here: git fetch origin tag $TAG --no-tags"; exit 1; }
for f in nandseq_core nandseq_lane nandseq_fifo; do git show "$TAG:src/$f.v" > $OUT/$f.v; done
cmp $OUT/nandseq_fifo.v ../src/nandseq_fifo.v || { echo "NOT PROVEN: src/nandseq_fifo.v is not the file of $TAG"; exit 1; }
echo "nandseq_fifo.v: the file of $TAG"
[ -n "${LANE_PROVEN:-}" ] || ./lane_v12.py      # core_v12_bugs.sh changes the core alone: once is enough for it
mv $OUT/nandseq_core.v $OUT/tag_core.v
sed "s/ID_VALUE = 32'h4E53_0102;/ID_VALUE = 32'h4E53_0200;/" $OUT/tag_core.v > $OUT/nandseq_core.v
diff $OUT/tag_core.v $OUT/nandseq_core.v > $OUT/id.diff || true
# one line is another one, and what it defines is used in one place: the register ID
[ "$(grep -c '^[<>]' $OUT/id.diff)" = 2 ] && [ "$(grep -c ID_VALUE $OUT/tag_core.v)" = 2 ] &&
	grep -q "REG_ID: *bus_rdata = ID_VALUE;" $OUT/tag_core.v ||
	{ echo "NOT PROVEN: the number in ID is not one line of the core of $TAG"; cat $OUT/id.diff; exit 1; }
echo "nandseq_core.v: the file of $TAG with one line changed, the number in ID:"
grep '^[<>]' $OUT/id.diff
CORE="hierarchy -top nandseq_core; proc; expose -evert t:nandseq_lane; memory_map; opt_expr; opt_clean; async2sync; opt_clean"
cat > $OUT/equiv.ys <<YS
read_verilog -sv nandseq_core.v
read_verilog -sv -lib nandseq_lane.v
$CORE
rename -top gold
design -stash gold
read_verilog -sv $CORE_V
read_verilog -sv -lib nandseq_lane.v
$CORE
delete -output nandseq_core/o:irq_flags nandseq_core/o:rx_heads
rename -top gate
design -stash gate
design -copy-from gold -as gold gold
design -copy-from gate -as gate gate
equiv_make gold gate equiv
hierarchy -top equiv
opt_clean
equiv_struct
equiv_simple -undef
equiv_induct -undef
equiv_status -assert
YS
(cd $OUT && yosys -q -l equiv.log equiv.ys) || { tail -5 $OUT/equiv.log; echo "NOT PROVEN, see formal/$OUT/equiv.log"; exit 1; }
grep -E "Of those cells|successfully proven" $OUT/equiv.log
