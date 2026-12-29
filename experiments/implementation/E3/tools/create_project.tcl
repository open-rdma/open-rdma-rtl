package require ::quartus::project
package require ::quartus::flow
# usage: quartus_sh -t create_project.tcl bundle project-dir family device target-mhz seed revision-name
if {$argc != 7} { error "Usage: bundle project-dir family device target-mhz seed revision-name" }
lassign $argv bundle work family device target_mhz seed revision
set bundle [file normalize $bundle]
set work [file normalize $work]
if {![string is double -strict $target_mhz] || $target_mhz <= 0} { error "Invalid MHz" }
if {![string is integer -strict $seed] || $seed < 1} { error "Invalid seed" }
if {![file isfile [file join $bundle manifest.json]]} { error "Missing RTL manifest" }
if {[file exists $work]} { error "Refusing existing project directory $work" }
file mkdir $work
cd $work
project_new $revision
set_global_assignment -name FAMILY $family
set_global_assignment -name DEVICE $device
set_global_assignment -name TOP_LEVEL_ENTITY e3_tx_benchmark
set_global_assignment -name PROJECT_OUTPUT_DIRECTORY output_files
set_global_assignment -name NUM_PARALLEL_PROCESSORS 4
set_global_assignment -name OPTIMIZATION_MODE "HIGH PERFORMANCE EFFORT"
set_global_assignment -name SEED $seed
set_global_assignment -name QIP_FILE [file join $bundle tx.qip]
# Single controlled clock; all I/O virtual except the real clock. No internal exceptions.
set_instance_assignment -name VIRTUAL_PIN ON -to *
set_instance_assignment -name VIRTUAL_PIN OFF -to CLK
set_instance_assignment -name MAX_FANOUT 64 -to boundary_RST_N
set_global_assignment -name SDC_FILE [file join [file dirname [file normalize [info script]]] .. quartus e3_tx_400mhz.sdc]
export_assignments
project_close
puts "Created $work/$revision.qpf"
