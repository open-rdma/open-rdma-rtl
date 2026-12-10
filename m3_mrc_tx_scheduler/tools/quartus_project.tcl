package require ::quartus::project
package require ::quartus::flow
if {$argc != 5} { error "Usage: <bundle> <new-project-dir> <family> <device> <project|compile>" }
lassign $argv bundle work family device mode
set bundle [file normalize $bundle]
set work [file normalize $work]
if {$mode ni {project compile}} { error "Invalid mode" }
if {[file exists $work]} { error "Refusing to overwrite project: $work" }
if {![file isfile [file join $bundle manifest.json]]} { error "Missing RTL manifest" }
set script_dir [file dirname [file normalize [info script]]]
file mkdir $work
file copy [file join $script_dir .. quartus m3_core_450mhz.sdc] [file join $work m3_core_450mhz.sdc]
cd $work
project_new m3_core_450mhz
set_global_assignment -name FAMILY $family
set_global_assignment -name DEVICE $device
set_global_assignment -name TOP_LEVEL_ENTITY m3_core_benchmark
set_global_assignment -name PROJECT_OUTPUT_DIRECTORY output_files
set_global_assignment -name NUM_PARALLEL_PROCESSORS 4
set_global_assignment -name SEED 1
set_global_assignment -name OPTIMIZATION_MODE "HIGH PERFORMANCE EFFORT"
# Preserve compiler stages so interrupted physical runs can resume.
set_global_assignment -name ENABLE_INTERMEDIATE_SNAPSHOTS ON
set_global_assignment -name QIP_FILE [file join $bundle m3.qip]
set_global_assignment -name SDC_FILE m3_core_450mhz.sdc
# Replicate the sampled reset instead of exempting any reset-to-register path.
set_instance_assignment -name MAX_FANOUT 32 -to reset_n_q
# Replicate high-fanout core controls instead of long centralized enable nets.
set_instance_assignment -name MAX_FANOUT 32 -to {dut|*}
set_instance_assignment -name VIRTUAL_PIN ON -to *
set_instance_assignment -name VIRTUAL_PIN OFF -to CLK
export_assignments
if {$mode eq "compile"} {
    execute_module -tool syn
    execute_module -tool fit
    execute_module -tool sta
}
project_close
puts "M3 core benchmark: [file join $work m3_core_450mhz.qpf]"
