package require ::quartus::project
package require ::quartus::flow
if {$argc < 5 || $argc > 8} { error "Usage: <bundle> <new-project-dir> <family> <device> <project|compile> ?target-mhz? ?seed? ?fit-margin-ns?" }
lassign $argv bundle work family device mode target_mhz seed fit_margin
if {$target_mhz eq ""} { set target_mhz 400 }
if {$seed eq ""} { set seed 1 }
if {$fit_margin eq ""} { set fit_margin 0 }
if {![string is double -strict $target_mhz] || $target_mhz < 50 || $target_mhz > 1000} { error "Invalid target MHz" }
if {![string is integer -strict $seed] || $seed < 1} { error "Invalid seed" }
set revision "rx_core_[string map {. p} [format %.6g $target_mhz]]mhz"
set period [format %.3f [expr {floor(1000000.0 / $target_mhz + 1.0e-9) / 1000.0}]]
if {![string is double -strict $fit_margin] || $fit_margin < 0 || $fit_margin >= $period} { error "Invalid fitter margin" }
set fit_period [format %.3f [expr {floor((double($period) - $fit_margin) * 1000.0 + 1.0e-9) / 1000.0}]]
set bundle [file normalize $bundle]
set work [file normalize $work]
if {$mode ni {project compile}} { error "Invalid mode: $mode" }
if {[file exists $work]} { error "Refusing to replace existing project: $work" }
if {![file isfile [file join $bundle manifest.json]]} { error "Missing RTL manifest" }
set script_dir [file dirname [file normalize [info script]]]
set stream [open [file join $script_dir .. quartus rx_core_400mhz.sdc] r]
set sdc [read $stream]
close $stream
if {$target_mhz != 400} {
    set sdc [string map [list "create_clock -name rx_clk -period 2.500" "create_clock -name rx_clk -period $period"] $sdc]
}
file mkdir $work
set stream [open [file join $work ${revision}.sdc] w]
puts -nonewline $stream $sdc
close $stream
set stream [open [file join $work ${revision}_fit.sdc] w]
set sdc_period $period
if {$target_mhz == 400} { set sdc_period 2.500 }
set fit_sdc [string map [list "create_clock -name rx_clk -period $sdc_period" "create_clock -name rx_clk -period $fit_period"] $sdc]
puts -nonewline $stream $fit_sdc
close $stream
set stream [open [file join $work timing_config.json] w]
puts $stream [format {{"target_mhz":%.6g,"period_ns":%.6f,"seed":%d,"revision":"%s","fit_margin_ns":%.6f,"fit_period_ns":%.6f}} $target_mhz $period $seed $revision $fit_margin $fit_period]
close $stream
cd $work
project_new $revision
set_global_assignment -name FAMILY $family
set_global_assignment -name DEVICE $device
set_global_assignment -name TOP_LEVEL_ENTITY rx_core_benchmark
set_global_assignment -name PROJECT_OUTPUT_DIRECTORY output_files
set_global_assignment -name NUM_PARALLEL_PROCESSORS 8
set_global_assignment -name OPTIMIZATION_MODE "HIGH PERFORMANCE EFFORT"
set_global_assignment -name SEED $seed
set_global_assignment -name QIP_FILE [file join $bundle rx.qip]
if {$fit_margin > 0} {
    set_global_assignment -name SDC_FILE ${revision}_fit.sdc
} else {
    set_global_assignment -name SDC_FILE ${revision}.sdc
}
# Wide functional interfaces remain dynamic and observable without a board pinout.
set_instance_assignment -name VIRTUAL_PIN ON -to *
set_instance_assignment -name VIRTUAL_PIN OFF -to CLK
# These same-clock OOC input samplers are not CDC synchronizers. Keep CDC
# checking enabled, and do not annotate the reset sampler or production DUT.
set measurement_buses {configureEpoch_value configureNetwork_cfg configureQp_cfg configureQp_index receiveProgress_index dmaAckPsn_index orderedFlagIn_enq_value flagDmaResponse_enq_value}
for {set lane 0} {$lane < 4} {incr lane} {
    lappend measurement_buses ports_${lane}_enq_value dmaCompletions_${lane}_enq_value
}
foreach port $measurement_buses {
    set_instance_assignment -name SYNCHRONIZER_IDENTIFICATION OFF -to "boundary_${port}*" -entity rx_core_benchmark
}
export_assignments
if {$mode eq "compile"} {
    execute_module -tool syn
    execute_module -tool fit
    # Overconstrain placement only. Sign off and reopen the GUI at the real clock.
    if {$fit_margin > 0} {
        remove_all_global_assignments -name SDC_FILE
        set_global_assignment -name SDC_FILE ${revision}.sdc
        export_assignments
    }
    execute_module -tool sta
}
project_close
puts "RX core benchmark: [file join $work ${revision}.qpf] ($target_mhz MHz, seed $seed)"
