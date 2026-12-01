package require ::quartus::project
package require ::quartus::flow
if {$argc != 5} { error "Usage: <bundle> <new-work-dir> <family> <device> <project|compile>" }
lassign $argv bundle work family device mode
set bundle [file normalize $bundle]
set work [file normalize $work]
if {$mode ni {project compile}} { error "Invalid mode" }
if {[file exists $work]} { error "Refusing to replace existing benchmark: $work" }
if {![file isfile [file join $bundle manifest.json]]} { error "Missing RTL manifest" }
file mkdir $work
set script_dir [file dirname [file normalize [info script]]]
file copy [file join $script_dir .. quartus m4_core_400mhz.sdc] [file join $work m4_core_400mhz.sdc]
cd $work
project_new m4_core_400mhz
set_global_assignment -name FAMILY $family
set_global_assignment -name DEVICE $device
set_global_assignment -name TOP_LEVEL_ENTITY m4_core_benchmark
set_global_assignment -name PROJECT_OUTPUT_DIRECTORY output_files
set_global_assignment -name NUM_PARALLEL_PROCESSORS 8
set_global_assignment -name OPTIMIZATION_MODE "HIGH PERFORMANCE EFFORT"
set_global_assignment -name QIP_FILE [file join $bundle m4.qip]
set_global_assignment -name SDC_FILE m4_core_400mhz.sdc
# Only the clock is a physical pin. Virtual I/O are not a board interface.
set_instance_assignment -name VIRTUAL_PIN ON -to *
set_instance_assignment -name VIRTUAL_PIN OFF -to CLK
export_assignments
if {$mode eq "compile"} {
    execute_module -tool syn
    execute_module -tool fit
    execute_module -tool sta
}
project_close
puts "Core benchmark: [file join $work m4_core_400mhz.qpf]"
