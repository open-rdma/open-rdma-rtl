package require ::quartus::project
package require ::quartus::sta
if {$argc != 1} { error "Usage: <core-project-without-extension>" }
set project [file normalize [lindex $argv 0]]
set out [file join [file dirname $project] timing_reports]
if {[file exists $out]} { error "Refusing to overwrite timing reports: $out" }
file mkdir $out
project_open $project
create_timing_netlist
read_sdc
update_timing_netlist
set clocks [get_clocks m0_clk]
if {[get_collection_size $clocks] != 1} { error "Expected exactly one m0_clk" }
foreach_in_collection clk $clocks {
    set period [get_clock_info $clk -period]
    if {$period > (1000.0 / 450.0) + 1.0e-9 || $period < (1000.0 / 450.0) - 0.001} {
        error "Clock is not 450 MHz (within 1 ps quantization)"
    }
}
report_clocks -file [file join $out clocks.rpt]
report_sdc -file [file join $out constraints.rpt]
check_timing -file [file join $out check_timing.rpt]
report_ucp -file [file join $out unconstrained_paths.rpt]
set regs [all_registers]
set core [get_registers {*core_*}]
if {[get_collection_size $core] < 100} { error "Core registers missing" }
set summary [open [file join $out summary.tsv] w]
set domains [open [file join $out domains.tsv] w]
puts $domains "corner\tcondition\tdomain\tslack_ns\tfrom\tto"
puts $summary "corner\tcondition\tgroup\tcheck\tslack_ns\tfrom\tto"
set index 0
set violations 0
foreach_in_collection op [get_available_operating_conditions -all] {
    incr index
    set_operating_conditions $op
    update_timing_netlist
    set condition [get_operating_conditions_info $op -display_name]
    report_clock_fmax_summary -file [file join $out corner_${index}_fmax.rpt]
    foreach {group endpoints} [list all_internal $regs core_internal $core] {
        foreach kind {setup hold recovery removal} {
            set report [file join $out corner_${index}_${group}_${kind}.rpt]
            report_timing -$kind -from $endpoints -to $endpoints -npaths 30 -detail full_path -file $report
            set paths [get_timing_paths -$kind -from $endpoints -to $endpoints -npaths 1]
            if {[get_collection_size $paths] == 0} {
                if {$kind eq "setup" || $kind eq "hold"} { error "No $group $kind paths" }
                puts $summary "$index\t$condition\t$group\t$kind\tN/A\t\t"
            }
            foreach_in_collection path $paths {
                set slack [get_path_info $path -slack]
                if {$slack < 0} { incr violations }
                puts $summary "$index\t$condition\t$group\t$kind\t$slack\t[get_node_info -name [get_path_info $path -from]]\t[get_node_info -name [get_path_info $path -to]]"
            }
        }
    }
    foreach domain {burstSplitter translator qpState processor frontend slotTable mrTable pgtTable} {
        set endpoints [get_registers *${domain}*]
        set paths [get_timing_paths -setup -from $regs -to $endpoints -npaths 1]
        foreach_in_collection path $paths {
            puts $domains "$index\t$condition\t$domain\t[get_path_info $path -slack]\t[get_node_info -name [get_path_info $path -from]]\t[get_node_info -name [get_path_info $path -to]]"
        }
    }
    report_min_pulse_width -nworst 20 -detail full_path -file [file join $out corner_${index}_min_pulse_width.rpt]
    flush $summary
    flush $domains
}
close $summary
close $domains
if {$index < 1} { error "No operating conditions" }
delete_timing_netlist
project_close
puts "Core-only benchmark reporting complete: $index corners, $violations negative checks."
# Machine verdict also checks pulse widths, constraints, payload banks and tests.
if {$violations > 0} { exit 2 }
