package require ::quartus::project
package require ::quartus::sta
project_open [lindex $argv 0]
create_timing_netlist
read_sdc
update_timing_netlist
foreach_in_collection op [get_available_operating_conditions -all] {
 if {[get_operating_conditions_info $op -display_name] ne "Slow vid2 100C Model"} { continue }
 set_operating_conditions $op
 update_timing_netlist
 set f [open [file join [lindex $argv 1] endpoints.tsv] w]
 set regs [all_registers]
 set paths [get_timing_paths -setup -from $regs -to $regs -npaths 30000 -nworst 1 -less_than_slack 0.2]
 foreach_in_collection p $paths {
  puts $f "[get_path_info $p -slack]\t[get_node_info -name [get_path_info $p -from]]\t[get_node_info -name [get_path_info $p -to]]"
 }
 close $f
 foreach {g pat} {sync {*|sync|*} compactor {*|compactor|*} replay {*replay_*} retx {*|retx|*} rx {*|rx|*} m3 {*|m3_*} m2 {*|m2|*} m0 {*|m0|*} dma {*|dma|*} rst {*boundary_RST_N*}} {
  set sel [get_registers $pat]
  if {[get_collection_size $sel] > 0} {
   report_timing -setup -from $sel -to $regs -npaths 3 -detail full_path -file [file join [lindex $argv 1] $g.rpt]
  }
 }
 break
}
delete_timing_netlist
project_close
