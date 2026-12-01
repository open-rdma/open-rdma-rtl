package require ::quartus::project
package require ::quartus::flow
if {[llength $::quartus(args)] != 5} {error "Usage: <bundle> <new-work> <family> <device> <compile|create>"}
lassign $::quartus(args) bundle work family device mode
set bundle [file normalize $bundle]
set work [file normalize $work]
if {$mode ni {create compile}} {error "Invalid mode"}
if {[file exists $work]} {error "Refusing to replace existing benchmark: $work"}
if {![file isfile [file join $bundle rtl m7_core_benchmark.v]]} {error "Missing registered-reset wrapper"}
file mkdir $work
file copy [file join [file dirname [file normalize [info script]]] .. quartus m7_core_400mhz.sdc] [file join $work m7_core_400mhz.sdc]
cd $work
project_new m7_core_400mhz
set_global_assignment -name FAMILY $family
set_global_assignment -name DEVICE $device
set_global_assignment -name TOP_LEVEL_ENTITY m7_core_benchmark
set_global_assignment -name PROJECT_OUTPUT_DIRECTORY output_files
set_global_assignment -name NUM_PARALLEL_PROCESSORS 8
set_global_assignment -name QIP_FILE [file join $bundle m7.qip]
set_global_assignment -name SDC_FILE m7_core_400mhz.sdc
# Stimulus/observation are virtual, not a board interface. CLK remains physical.
set_instance_assignment -name VIRTUAL_PIN ON -to *
set_instance_assignment -name VIRTUAL_PIN OFF -to CLK
export_assignments
if {$mode eq "compile"} {
    execute_module -tool syn
    execute_module -tool fit
    execute_module -tool sta
}
project_close
puts "M7 core benchmark: [file join $work m7_core_400mhz.qpf]"
