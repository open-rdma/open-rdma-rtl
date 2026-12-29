package require ::quartus::project
package require ::quartus::sta
# usage: quartus_sh -t report_all_corners.tcl project-without-extension reports-dir revision
if {$argc != 3} { error "Usage: project-without-extension reports-dir revision" }
set project [file normalize [lindex $argv 0]]
set out [file normalize [lindex $argv 1]]
set revision [lindex $argv 2]
if {[file exists $out]} { error "Refusing existing reports dir $out" }
file mkdir $out
project_open $project
create_timing_netlist
read_sdc
update_timing_netlist
set clocks [get_clocks *]
if {[get_collection_size $clocks] != 1} { error "Expected exactly one clock" }
foreach_in_collection clk $clocks {
    if {[get_clock_info $clk -name] ne "e3_clk" || abs([get_clock_info $clk -period] - 2.5) > 0.00001} {
        error "Expected controlled e3_clk at 2.500 ns"
    }
}
report_clocks -file [file join $out clocks.rpt]
report_sdc -file [file join $out constraints.rpt]
check_timing -file [file join $out check_timing.rpt]
report_ucp -file [file join $out unconstrained_paths.rpt]
set regs [all_registers]
set core [get_registers {*dut|*}]
if {[get_collection_size $core] < 1000} { error "Production core registers missing" }
set summary [open [file join $out summary.tsv] w]
puts $summary "corner\tcondition\tgroup\tcheck\tslack_ns\tfrom\tto"
set tns [open [file join $out path_set_tns.tsv] w]
puts $tns "corner\tcondition\tgroup\tcheck\trequested_max_paths\treported_paths\tunique_endpoints\tnegative_endpoints\ttns_ns\tcoverage"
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
            # Path-set TNS: one worst path per endpoint pair, requested up to
            # 100000 paths. This is NOT claimed as full-design TNS unless the
            # requested set exhausts the path set; coverage is emitted explicitly.
            set max_paths 100000
            set tns_paths [get_timing_paths -$kind -from $endpoints -to $endpoints -npaths $max_paths]
            set path_count [get_collection_size $tns_paths]
            if {$path_count == 0} {
                puts $tns "$index\t$condition\t$group\t$kind\t$max_paths\t0\t0\t0\t0.000000000\tNO_PATHS"
            } else {
                array unset endpoint_slack
                set reported_count 0
                foreach_in_collection path $tns_paths {
                    incr reported_count
                    set from_node [get_node_info -name [get_path_info $path -from]]
                    set to_node [get_node_info -name [get_path_info $path -to]]
                    set key "$from_node|$to_node"
                    set slack [get_path_info $path -slack]
                    if {![info exists endpoint_slack($key)] || $slack < $endpoint_slack($key)} {
                        set endpoint_slack($key) $slack
                    }
                }
                set total 0.0
                set negative 0
                foreach key [array names endpoint_slack] {
                    if {$endpoint_slack($key) < 0} {
                        set total [expr {$total - $endpoint_slack($key)}]
                        incr negative
                    }
                }
                set unique [array size endpoint_slack]
                if {$reported_count < $max_paths} {
                    set coverage "EXHAUSTIVE_REQUESTED_PATH_SET"
                } else {
                    set coverage "TRUNCATED_PATH_SET_NOT_FULL_DESIGN"
                }
                puts $tns "$index\t$condition\t$group\t$kind\t$max_paths\t$reported_count\t$unique\t$negative\t[format %.9f $total]\t$coverage"
            }
        }
    }
    report_min_pulse_width -nworst 20 -detail full_path -file [file join $out corner_${index}_min_pulse_width.rpt]
    flush $summary
    flush $tns
}
close $summary
close $tns
if {$index < 1} { error "No operating conditions" }
delete_timing_netlist
project_close
puts "E3 reporting complete: $index corners, $violations negative checks."
# Negative slack is data, not a script failure: preserve reports for analysis.
