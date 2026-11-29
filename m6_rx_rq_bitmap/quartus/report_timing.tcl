# 用法：quartus_sta -t report_timing.tcl <project>
package require ::quartus::project
package require ::quartus::sta
if {[llength $argv] != 1} { error "必须指定 project" }
project_open [lindex $argv 0]
create_timing_netlist
read_sdc
set failed 0
set cornerIndex 0
foreach_in_collection corner [get_available_operating_conditions -all] {
    set_operating_conditions $corner
    update_timing_netlist
    incr cornerIndex
    set label "corner${cornerIndex}"
    foreach kind {setup hold recovery removal} {
        report_timing -$kind -npaths 20 -detail full_path \
            -file "output_files/m6_${label}_${kind}.rpt"
        set paths [get_timing_paths -$kind -npaths 1]
        set pathCount 0
        foreach_in_collection path $paths {
            incr pathCount
            set slack [get_path_info -slack $path]
            puts "$corner $kind worst_slack=$slack ns"
            if {$slack < 0} { set failed 1 }
        }
        if {$pathCount == 0 && $kind in {setup hold}} {
            error "$corner 缺少 $kind 路径：检查约束和核心是否被裁剪，不能判断通过"
        }
    }
    report_clock_fmax_summary -file "output_files/m6_${label}_fmax.rpt"
}
if {$cornerIndex == 0} { error "没有可分析的 operating corner，不能判断时序" }
report_ucp -file output_files/m6_unconstrained.rpt
check_timing -file output_files/m6_check_timing.rpt
delete_timing_netlist
project_close
if {$failed} { error "存在负 slack；400 MHz 时序检查失败，详见 m6_* 报告" }
puts "已完成所有 corner 时序报告；仍须审阅 unconstrained/check_timing 和复位豁免范围。"
