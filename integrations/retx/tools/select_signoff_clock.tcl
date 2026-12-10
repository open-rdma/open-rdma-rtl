package require ::quartus::project
if {$argc != 2} { error "Usage: <fitted-project-without-extension> <signoff-sdc>" }
lassign $argv project sdc
set project [file normalize $project]
set sdc [file normalize $sdc]
if {![file isfile "${project}.qpf"] || ![file isfile $sdc]} { error "Missing fitted project or signoff SDC" }
project_open $project
# Change analysis constraints only; do not run synthesis or Fitter here.
remove_all_global_assignments -name SDC_FILE
set_global_assignment -name SDC_FILE $sdc
export_assignments
project_close
