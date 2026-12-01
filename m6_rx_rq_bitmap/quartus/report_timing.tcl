# Usage: quartus_sta -t report_timing.tcl <project>
package require ::quartus::project
package require ::quartus::sta
if {[llength $argv] != 1} { error "Expected project path" }
set project [file normalize [lindex $argv 0]]
cd [file dirname $project]
set out [file normalize output_files]
project_open $project
create_timing_netlist
read_sdc
update_timing_netlist
set clocks [get_clocks *]
if {[get_collection_size $clocks] != 1} { error "Expected exactly one clock" }
foreach_in_collection clk $clocks {
    if {[get_clock_info $clk -name] ne "m6_clk" || abs([get_clock_info $clk -period] - 2.5) > 0.00001} {
        error "Expected m6_clk at 400 MHz (2.5 ns)"
    }
}
report_clocks -file [file join $out m6_clocks.rpt]
report_sdc -file [file join $out m6_constraints.rpt]
report_ucp -file [file join $out m6_unconstrained.rpt]
check_timing -file [file join $out m6_check_timing.rpt]
set regs [all_registers]
set core [get_registers {*core_*}]
if {[get_collection_size $core] < 1000} { error "M6 core registers missing or optimized away" }
set summary [open [file join $out m6_summary.tsv] w]
puts $summary "corner\tcondition\tgroup\tcheck\tslack_ns\tfrom\tto"
set cornerIndex 0
set failed 0
set corners [get_available_operating_conditions -all]
set expectedCorners [get_collection_size $corners]
foreach_in_collection corner $corners {
    set_operating_conditions $corner
    update_timing_netlist
    incr cornerIndex
    set condition [get_operating_conditions_info $corner -display_name]
    foreach group {all internal core_internal} {
        set endpoints {}
        if {$group eq "internal"} { set endpoints [list -from $regs -to $regs] }
        if {$group eq "core_internal"} { set endpoints [list -from $core -to $core] }
        foreach kind {setup hold recovery removal} {
            set filename "m6_corner${cornerIndex}_${group}_${kind}.rpt"
            report_timing -$kind {*}$endpoints -npaths 30 -detail full_path -file [file join $out $filename]
            set paths [get_timing_paths -$kind {*}$endpoints -npaths 1]
            if {[get_collection_size $paths] == 0} {
                if {$kind in {setup hold}} { error "$condition missing $group $kind paths" }
                puts $summary "$cornerIndex\t$condition\t$group\t$kind\tN/A\t\t"
            }
            foreach_in_collection path $paths {
                set slack [get_path_info $path -slack]
                if {$slack < 0} { set failed 1 }
                puts $summary "$cornerIndex\t$condition\t$group\t$kind\t$slack\t[get_node_info -name [get_path_info $path -from]]\t[get_node_info -name [get_path_info $path -to]]"
                puts "$condition $group $kind worst_slack=$slack ns"
            }
        }
    }
    report_clock_fmax_summary -file [file join $out m6_corner${cornerIndex}_fmax.rpt]
    report_min_pulse_width -nworst 20 -detail full_path -file [file join $out m6_corner${cornerIndex}_min_pulse_width.rpt]
    flush $summary
}
close $summary
if {$cornerIndex == 0} { error "No operating corners" }
delete_timing_netlist
project_close
set complete [open [file join $out m6_complete.tsv] w]
puts $complete "corners\tperiod_ns"
puts $complete "$expectedCorners\t2.5"
close $complete
if {$failed} { exit 2 }
puts "All-corner timing reports complete; automated verdict must also check pulse width and constraint coverage."
