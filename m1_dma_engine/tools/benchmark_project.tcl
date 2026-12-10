package require ::quartus::project
package require ::quartus::flow
if {$argc != 6} { error "Usage: <bundle> <new-work-dir> <family> <device> <project|compile> <seed>" }
lassign $argv bundle work family device mode seed
set bundle [file normalize $bundle]
set work [file normalize $work]
if {$mode ni {project compile}} { error "Invalid mode" }
if {[file exists $work]} { error "Refusing to replace existing project: $work" }
if {![file isfile [file join $bundle manifest.json]]} { error "Missing RTL manifest" }
file mkdir $work
set script_dir [file dirname [file normalize [info script]]]
file copy [file join $script_dir .. quartus m1_core_450mhz.sdc] [file join $work m1_core_450mhz.sdc]
cd $work
project_new m1_core_450mhz
set_global_assignment -name FAMILY $family
set_global_assignment -name DEVICE $device
set_global_assignment -name TOP_LEVEL_ENTITY m1_core_benchmark
set_global_assignment -name PROJECT_OUTPUT_DIRECTORY output_files
set_global_assignment -name NUM_PARALLEL_PROCESSORS 8
set_global_assignment -name OPTIMIZATION_MODE "HIGH PERFORMANCE EFFORT"
set_global_assignment -name SEED $seed
set_global_assignment -name QIP_FILE [file join $bundle m1.qip]
set_global_assignment -name SDC_FILE m1_core_450mhz.sdc
set_instance_assignment -name VIRTUAL_PIN ON -to *
set_instance_assignment -name VIRTUAL_PIN OFF -to CLK
export_assignments
if {$mode eq "compile"} {
    execute_module -tool syn
    execute_module -tool fit
    execute_module -tool sta
}
project_close
puts "M1 core benchmark: [file join $work m1_core_450mhz.qpf]"
