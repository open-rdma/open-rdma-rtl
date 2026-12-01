# Post-fit reporting only. The iteration runner also validates constraints,
# Fmax, pulse width, unconstrained paths and functional regressions.
package require ::quartus::project
package require ::quartus::sta
if {[llength $::quartus(args)] != 1} {error "Usage: report_timing.tcl <project>"}
set project [file normalize [lindex $::quartus(args) 0]]
if {[file extension $project] eq ".qpf"} {set project [file rootname $project]}
set out [file join [file dirname $project] timing_reports]
if {[file exists $out]} {error "Refusing to overwrite timing reports: $out"}
file mkdir $out
project_open $project
create_timing_netlist
read_sdc
update_timing_netlist
set clocks [get_clocks *]
if {[get_collection_size $clocks] != 1} {error "Expected exactly one clock"}
foreach_in_collection clk $clocks {
    if {[get_clock_info $clk -name] ne "CLK" ||
            abs([get_clock_info $clk -period] - 2.5) > 0.00001} {
        error "Expected CLK at 400 MHz (2.500 ns)"
    }
}
report_clocks -file [file join $out clocks.rpt]
report_sdc -file [file join $out constraints.rpt]
check_timing -file [file join $out check_timing.rpt]
report_ucp -file [file join $out unconstrained_paths.rpt]
set core [get_registers {*dut_*}]
if {[get_collection_size $core] < 1000} {error "M7 core registers missing"}
foreach lane {0 1 2 3} {
    if {[get_collection_size [get_registers *dut_lanes_${lane}*]] < 100} {
        error "M7 lane $lane missing"
    }
}
set summary [open [file join $out summary.tsv] w]
puts $summary "corner\tcondition\tgroup\tcheck\tslack_ns\tfrom\tto"
set index 0
set violations 0
foreach_in_collection op [get_available_operating_conditions -all] {
    incr index
    set_operating_conditions $op
    update_timing_netlist
    set condition [get_operating_conditions_info $op -display_name]
    report_clock_fmax_summary -file [file join $out corner_${index}_fmax.rpt]
    foreach group {all_paths core_internal} {
        set endpoints {}
        if {$group eq "core_internal"} {set endpoints [list -from $core -to $core]}
        foreach kind {setup hold recovery removal} {
            set report [file join $out corner_${index}_${group}_${kind}.rpt]
            report_timing -$kind {*}$endpoints -npaths 30 -detail full_path -file $report
            set paths [get_timing_paths -$kind {*}$endpoints -npaths 1]
            if {[get_collection_size $paths] == 0} {
                if {$kind in {setup hold}} {error "No $group $kind paths"}
                puts $summary "$index\t$condition\t$group\t$kind\tN/A\t\t"
            }
            foreach_in_collection path $paths {
                set slack [get_path_info $path -slack]
                if {![string is double -strict $slack]} {error "Invalid slack: $slack"}
                if {$slack < 0} {incr violations}
                puts $summary "$index\t$condition\t$group\t$kind\t$slack\t[get_node_info -name [get_path_info $path -from]]\t[get_node_info -name [get_path_info $path -to]]"
            }
        }
    }
    report_min_pulse_width -nworst 20 -detail full_path -file [file join $out corner_${index}_min_pulse_width.rpt]
    flush $summary
}
close $summary
if {$index < 1} {error "No operating conditions"}
delete_timing_netlist
project_close
puts "M7 reporting complete: $index corners, $violations negative checks."
if {$violations > 0} {exit 2}
