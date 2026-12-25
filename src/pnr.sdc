# While the layout is made: as at sign-off, and 0.05 ns more on the paths that can fail, because their wires are only estimated.
# PL_ and GRT_RESIZER_HOLD_SLACK_MARGIN add 0.1 ns, so these paths leave the last repair with 0.15 ns more than they need.
source [file dirname $::env(PNR_SDC_FILE)]/signoff.sdc
if {[llength $hold_near]} { set_clock_uncertainty -hold 0.30 $hold_near }
if {[llength $hold_sram]} { set_clock_uncertainty -hold 0.40 $hold_sram }
