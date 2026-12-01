# Post-fit, all-corner timing reports. External tester I/O is not board sign-off.
package require ::quartus::project
package require ::quartus::sta
if {$argc != 2} { error "Usage: report_sta.tcl work virtual|physical" }
lassign $argv work mode
if {$mode ni {virtual physical}} { error "Invalid mode" }
cd [file normalize $work]
set out reports
if {[file exists $out]} { error "Refusing to overwrite existing reports: $out" }
file mkdir $out
project_open m8
create_timing_netlist
read_sdc
update_timing_netlist
set clocks [get_clocks m8_clk]
if {[get_collection_size [get_clocks *]] != 1 || [get_collection_size $clocks] != 1} {
    error "Expected exactly one clock: m8_clk"
}
foreach_in_collection clock $clocks {
    if {abs([get_clock_info $clock -period] - 2.500) > 0.00001} {
        error "Clock period is not 2.500 ns"
    }
}
report_clocks -file $out/clocks.rpt
report_sdc -file $out/constraints.rpt
set registers [all_registers]
set core [get_registers {*core_*}]
if {[get_collection_size $core] < 100} { error "M8 core registers missing" }
set summary [open $out/summary.tsv w]
puts $summary "corner\tcondition\tgroup\tcheck\tslack_ns\tfrom\tto"
set index 0
set violations 0
foreach_in_collection op [get_available_operating_conditions -all] {
    incr index
    set_operating_conditions $op
    update_timing_netlist
    set condition [get_operating_conditions_info $op -display_name]
    report_clock_fmax_summary -file $out/corner_${index}_fmax.rpt
    check_timing -file $out/corner_${index}_check_timing.rpt
    report_ucp -file $out/corner_${index}_unconstrained.rpt
    set groups [list all_internal $registers core_internal $core]
    if {$mode eq "physical"} { lappend groups all_paths {} }
    foreach {group endpoints} $groups {
        foreach kind {setup hold recovery removal} {
            set options [list -$kind]
            if {$group ne "all_paths"} { lappend options -from $endpoints -to $endpoints }
            report_timing {*}$options -npaths 30 -detail full_path \
                -file $out/corner_${index}_${group}_${kind}.rpt
            set paths [get_timing_paths {*}$options -npaths 1]
            if {[get_collection_size $paths] == 0} {
                if {$kind in {setup hold}} { error "No $group $kind paths" }
                puts $summary "$index\t$condition\t$group\t$kind\tN/A\t\t"
            }
            foreach_in_collection path $paths {
                set slack [get_path_info $path -slack]
                if {$slack < 0} { incr violations }
                puts $summary "$index\t$condition\t$group\t$kind\t$slack\t[get_node_info -name [get_path_info $path -from]]\t[get_node_info -name [get_path_info $path -to]]"
            }
        }
    }
    report_min_pulse_width -nworst 20 -detail full_path \
        -file $out/corner_${index}_min_pulse_width.rpt
    flush $summary
}
close $summary
if {$index == 0} { error "No operating conditions" }
delete_timing_netlist
project_close
puts "M8 400 MHz post-fit: $index corners, $violations negative checks, mode=$mode"
puts "Virtual tester I/O and external reset release are NOT board sign-off."
if {$violations} { exit 2 }
