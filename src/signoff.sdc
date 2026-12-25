# What the finished layout has to meet: LibreLane's own constraints, with one difference. A register that only holds its own value
# (Q, a multiplexer, D) needs less hold slack than one that gets its value from somewhere else: 0.05 ns, not 0.25.
# librelane_plugin_hold.py says why. Its lists have all the others; until there is a list, everything needs 0.25 ns.
source $::env(FALLBACK_SDC)
set hold_near {}
set hold_sram {}
set hold_lists [glob -nocomplain [file dirname $::env(STEP_DIR)]/*/registers.txt]
if {[llength $hold_lists]} {
	foreach hold_list $hold_lists {
		set hold_file [open $hold_list]
		foreach {hold_register hold_slack hold_start} [read $hold_file] { lappend hold_near [get_pins $hold_register/CLK] }
		close $hold_file
	}
	set hold_sram [get_pins -quiet -of_objects [get_cells -quiet -filter "ref_name=~RM_IHPSG13_*" *] -filter "name=~*CLK"]
	set_clock_uncertainty -hold 0.05 [all_clocks]
	if {[llength $hold_near]} {
		set_clock_uncertainty -setup $::env(CLOCK_UNCERTAINTY_CONSTRAINT) $hold_near
		set_clock_uncertainty -hold 0.25 $hold_near
	}
	if {[llength $hold_sram]} {
		set_clock_uncertainty -setup $::env(CLOCK_UNCERTAINTY_CONSTRAINT) $hold_sram
		set_clock_uncertainty -hold 0.35 $hold_sram
	}
	puts "\[INFO] Hold: 0.25 ns at [llength $hold_near] registers, 0.35 at [llength $hold_sram] SRAM, 0.05 at all others"
}
