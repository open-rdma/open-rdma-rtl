package require ::quartus::project
package require ::quartus::sta
if {$argc < 1 || $argc > 3} { error "Usage: <project-without-extension> ?target-mhz? ?fullchain?" }
set target_mhz 400
if {$argc >= 2} { set target_mhz [lindex $argv 1] }
if {![string is double -strict $target_mhz] || $target_mhz < 50 || $target_mhz > 1000} { error "Invalid target MHz" }
set expected_period [expr {floor(1000000.0 / $target_mhz + 1.0e-9) / 1000.0}]
set project [file normalize [lindex $argv 0]]
set out [file join [file dirname $project] timing_reports]
if {[file exists $out]} { error "Refusing to overwrite timing reports: $out" }
file mkdir $out
project_open $project
create_timing_netlist
read_sdc
update_timing_netlist
set clocks [get_clocks *]
if {[get_collection_size $clocks] != 1} { error "Expected exactly one clock" }
foreach_in_collection clk $clocks {
    if {[get_clock_info $clk -name] ne "tx_clk" || abs([get_clock_info $clk -period] - $expected_period) > 0.00001} {
        error "Expected tx_clk at $target_mhz MHz"
    }
}
report_clocks -file [file join $out clocks.rpt]
report_sdc -file [file join $out constraints.rpt]
check_timing -file [file join $out check_timing.rpt]
report_ucp -file [file join $out unconstrained_paths.rpt]
set regs [all_registers]
set core [get_registers {*dut|*}]
if {[get_collection_size $core] < 1000} { error "Production core registers missing" }
set inventory [open [file join $out registers.tsv] w]
puts $inventory "group\tregisters"
puts $inventory "all_internal\t[get_collection_size $regs]"
puts $inventory "core_internal\t[get_collection_size $core]"
set groups {m0 {*m0_*} m1 {*dma*} m2 {*packetizer*} m3 {*scheduler*} boundary {*boundary_*}}
if {$argc == 3} {
    if {[lindex $argv 2] ne "fullchain" || $target_mhz != 200} { error "Invalid benchmark" }
    set groups {
        m0 {*|m0|*} m1 {*|dma|*} m2 {*|m2|*} m3 {*|m3_*}
        m4 {*buffer_lanes_*} m5 {*parser_*} m6 {*window_*} m7 {*dma_lanes_*} m8 {*ordered_*}
        m9 {*|state|*} m10 {*|report|*} m11 {*|retry|*}
        compactor {*|compactor|*} replay {*replay_*} boundary {*boundary_*}
    }
}
foreach {name pattern} $groups {
    puts $inventory "$name\t[get_collection_size [get_registers $pattern]]"
}
close $inventory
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
    foreach {group endpoints} [list all_internal $regs core_internal $core] {
        foreach kind {setup hold recovery removal} {
            report_timing -$kind -from $endpoints -to $endpoints -npaths 30 -detail full_path -file [file join $out corner_${index}_${group}_${kind}.rpt]
            set paths [get_timing_paths -$kind -from $endpoints -to $endpoints -npaths 1]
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
    report_min_pulse_width -nworst 20 -detail full_path -file [file join $out corner_${index}_min_pulse_width.rpt]
    flush $summary
}
close $summary
if {$index < 1} { error "No operating conditions" }
delete_timing_netlist
project_close
puts "TX reporting complete: $index corners, $violations negative checks."
if {$violations > 0} { exit 2 }
