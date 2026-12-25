#!/bin/bash
# Does core_v12.sh notice? One wrong word at a time goes into a copy of nandseq_core.v, and each of them must
# leave the proof with something it cannot prove. A copy that Yosys cannot even read is an error, not a catch.
#
#   cd formal && ./core_v12_bugs.sh          one or two minutes; the last line says how many were caught
set -uo pipefail
cd "$(dirname "$0")"
D=core_v12_bug; rm -rf $D $D.v; n=0; caught=0
bug() {      # what is wrong, the text in the core, the text instead of it
	n=$((n + 1))
	python3 - "$2" "$3" > $D.v <<'PY' || { echo "ERROR   $1: the text is not in the core once"; return; }
import sys
text, (old, new) = open("../src/nandseq_core.v").read(), sys.argv[1:]
sys.exit(1) if text.count(old) != 1 else sys.stdout.write(text.replace(old, new))
PY
	if LANE_PROVEN=1 ./core_v12.sh "$PWD/$D.v" $D > /dev/null 2>&1; then echo "MISSED  $1"
	elif u=$(sed -n 's/^ERROR: Found \([0-9]* unproven\).*/\1/p' $D/equiv.log 2> /dev/null) && [ -n "$u" ]; then echo "caught  $1 ($u)"; caught=$((caught + 1))
	else echo "ERROR   $1: $(tail -1 $D/equiv.log 2> /dev/null)"; fi
}
bug "ID says 2.1"                                    "32'h4E53_0200" "32'h4E53_0201"
bug "ID still says 1.2"                              "32'h4E53_0200" "32'h4E53_0102"
bug "DBG_CFGINFO says 33 instructions"               "10'd0, 6'd32, 4'd0" "10'd0, 6'd33, 4'd0"
bug "the power pin shows the delay, not the pulse"   "(trig_state_n == T_PULSE) ^" "(trig_state_n == T_DELAY) ^"
bug "the power pin moves one cycle late"             "(trig_state_n == T_PULSE) ^" "(trig_state_q == T_PULSE) ^"
bug "the cut ends one cycle late"                    "trig_cnt_q == 24'd1" "trig_cnt_q == 24'd0"
bug "a write to a trigger that waits does not stop it" "bus_wdata[0] ? T_ARMED : T_OFF" "bus_wdata[0] ? T_ARMED : trig_state_n"
bug "clearing an IRQ flag wins over setting it"      "(irq_q & ~irq_clr_all) | irq_set_all" "(irq_q | irq_set_all) & ~irq_clr_all"
bug "an output enable is not inverted"               "oe_q    <= dirs_n ^ oeinv_n" "oe_q    <= dirs_n"
bug "the trigger has a pin after a reset"            "trig_ctrl_q  <= 12'h700" "trig_ctrl_q  <= 12'h600"
rm -rf $D $D.v
echo "$caught of $n caught"
[ $caught = $n ]
