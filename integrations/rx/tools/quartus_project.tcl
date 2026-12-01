package require ::quartus::project
package require ::quartus::flow
if {$argc != 5} { error "Usage: <bundle> <new-project-dir> <family> <device> <project|compile>" }
lassign $argv bundle work family device mode
set bundle [file normalize $bundle]
set work [file normalize $work]
if {$mode ni {project compile}} { error "Invalid mode: $mode" }
if {[file exists $work]} { error "Refusing to replace existing project: $work" }
if {![file isfile [file join $bundle manifest.json]]} { error "Missing RTL manifest" }
set script_dir [file dirname [file normalize [info script]]]
file mkdir $work
file copy [file join $script_dir .. quartus rx_core_400mhz.sdc] [file join $work rx_core_400mhz.sdc]
cd $work
project_new rx_core_400mhz
set_global_assignment -name FAMILY $family
set_global_assignment -name DEVICE $device
set_global_assignment -name TOP_LEVEL_ENTITY rx_core_benchmark
set_global_assignment -name PROJECT_OUTPUT_DIRECTORY output_files
set_global_assignment -name NUM_PARALLEL_PROCESSORS 8
set_global_assignment -name OPTIMIZATION_MODE "HIGH PERFORMANCE EFFORT"
set_global_assignment -name QIP_FILE [file join $bundle rx.qip]
set_global_assignment -name SDC_FILE rx_core_400mhz.sdc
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
    execute_module -tool sta
}
project_close
puts "RX core benchmark: [file join $work rx_core_400mhz.qpf]"
