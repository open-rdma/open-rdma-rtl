package require ::quartus::project
package require ::quartus::flow
if {$argc != 1} { error "Usage: <routed-project-without-extension>" }
project_open [file normalize [lindex $argv 0]]
execute_module -tool sta
project_close
