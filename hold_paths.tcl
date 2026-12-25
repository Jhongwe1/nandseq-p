# For librelane_plugin_hold.py: the short paths of the design as it is now, one line each: corner, slack, start, end.
#
# The slack is the real one: propagated clocks and LibreLane's derate on every delay, but no clock uncertainty.
# Wires: the extracted ones if there are any, else the ones of the global routing, else a guess from the placement.
source $::env(SCRIPTS_DIR)/openroad/common/io.tcl
read_current_odb
set_propagated_clock [all_clocks]
set_clock_uncertainty -hold 0 [all_clocks]
if {[llength $::env(HOLD_SPEFS)]} {
	foreach {corner spef} $::env(HOLD_SPEFS) { log_cmd read_spef -corner $corner $spef }
} else {
	source $::env(SCRIPTS_DIR)/openroad/common/set_rc.tcl
	log_cmd estimate_parasitics [expr {[grt::have_routes] ? "-global_routing" : "-placement"}]
}

set out [open $::env(HOLD_PATHS) w]
proc list_paths {corner args} {
	set ends {}
	foreach end [find_timing_paths -path_delay min -corner $corner {*}$args] {
		set a [get_full_name [get_property $end startpoint]]
		set b [get_full_name [get_property $end endpoint]]
		puts $::out "$corner [get_property $end slack] $a $b"
		dict incr ends $b
		if {[file dirname $a] ne [file dirname $b]} { dict incr ends $b 1000000 }
	}
	return $ends
}
foreach corner $::env(HOLD_CORNERS) {
	# The worst path to a register often starts at the register itself. So take a few paths to every end, and more to those
	# where all of them were of that kind, until there is one from elsewhere or no other below the limit.
	set to {}
	for {set n 4} {$n < 2000} {set n [expr {8 * $n}]} {
		set ends [list_paths $corner {*}$to -slack_max $::env(HOLD_LIMIT) -unique_paths_to_endpoint -endpoint_path_count $n -group_path_count 1000000]
		set more [dict keys [dict filter $ends script {end paths} {expr {$paths == $n}}]]
		puts "\[INFO] $corner: up to $n paths each to [dict size $ends] ends, [llength $more] of them need a closer look"
		if {![llength $more]} break
		set to [list -to [get_pins $more]]
	}
	foreach end $more { puts $out "$corner 0 too_many_to_list/Q $end" }
	list_paths $corner -from [all_inputs -no_clocks]
	list_paths $corner -to [all_outputs]
	foreach macro $::env(HOLD_MACROS) { list_paths $corner -to [get_cells $macro] -group_path_count 1000 }
}
close $out
