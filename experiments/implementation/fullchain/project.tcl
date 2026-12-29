package require ::quartus::project
package require ::quartus::flow
if {$argc != 2} { error "Usage: iteration-dir seed" }
lassign $argv run seed
set run [file normalize $run]
if {$seed ni {1 2}} { error "Invalid seed" }
foreach name {chain.qip rtl-manifest.json validation.json clock.sdc} {
    if {![file isfile [file join $run $name]]} { error "Missing $name" }
}
set work [file join $run project]
if {[file exists $work]} { error "Refusing existing project" }
file mkdir $work
cd $work
set rev full_chain_200mhz
file copy [file join $run clock.sdc] ${rev}.sdc
project_new $rev
set_global_assignment -name FAMILY "Agilex 7"
set_global_assignment -name DEVICE AGIB027R29A1E2VC
set_global_assignment -name TOP_LEVEL_ENTITY full_chain_ooc
set_global_assignment -name PROJECT_OUTPUT_DIRECTORY output_files
set_global_assignment -name NUM_PARALLEL_PROCESSORS 8
set_global_assignment -name OPTIMIZATION_MODE "HIGH PERFORMANCE EFFORT"
set_global_assignment -name SEED $seed
set_global_assignment -name QIP_FILE [file join $run chain.qip]
# Synchronous reset and journal enables were routing dominated in the
# initial fit. Do not remove or relax any register-to-register timing arcs.
set_instance_assignment -name MAX_FANOUT 64 -to boundary_RST_N
set_instance_assignment -name ALLOW_REGISTER_RETIMING OFF -to boundary_RST_N
foreach pattern {*|state|journalWriteMask* *|state|journalWriteData* *|state|reserveAccept* *|state|feedbackPhase* *|m3_maxHighBurst* *|replay_requestQ* *|reorder|recvComplete*} {
    set_instance_assignment -name MAX_FANOUT 32 -to $pattern
}
set_instance_assignment -name ALLOW_REGISTER_RETIMING OFF -to {*|state|journalWriteMask*}
set_instance_assignment -name DONT_MERGE_REGISTER ON -to {*|parser_decoders_*_cfg*}
# Tighter optimization budget only; TimeQuest always signs off at 5 ns.
set fd [open ${rev}.sdc r]
set real_sdc [read $fd]
close $fd
set fd [open ${rev}_fit.sdc w]
puts -nonewline $fd [string map {"-period 5.000" "-period 3.750"} $real_sdc]
close $fd
set_global_assignment -name SDC_FILE ${rev}_fit.sdc
set_instance_assignment -name VIRTUAL_PIN ON -to *
set_instance_assignment -name VIRTUAL_PIN OFF -to CLK
export_assignments
execute_module -tool syn
execute_module -tool fit
remove_all_global_assignments -name SDC_FILE
set_global_assignment -name SDC_FILE ${rev}.sdc
export_assignments
execute_module -tool sta
project_close
