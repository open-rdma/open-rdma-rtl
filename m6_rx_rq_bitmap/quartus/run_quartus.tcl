# 用法：quartus_sh -t run_quartus.tcl <DEVICE> <FAMILY> ?virtual|physical?
# virtual 仅用于不依赖板级 pinout 的完整布局布线评估，不等同板级可运行工程。
package require ::quartus::project
package require ::quartus::flow
if {[llength $argv] < 2 || [llength $argv] > 3} {
    error "必须指定实际器件：quartus_sh -t run_quartus.tcl DEVICE FAMILY ?virtual|physical?"
}
lassign $argv device family mode
if {$mode eq ""} { set mode virtual }
if {$mode ni {virtual physical}} { error "模式必须为 virtual 或 physical" }
set root [file dirname [file normalize [info script]]]
cd $root
set project m6_400mhz
project_new $project -overwrite
set_global_assignment -name FAMILY $family
set_global_assignment -name DEVICE $device
set_global_assignment -name TOP_LEVEL_ENTITY mkRxRqQuartusTop
set_global_assignment -name PROJECT_OUTPUT_DIRECTORY output_files
set_global_assignment -name QIP_FILE m6.qip
set_global_assignment -name SDC_FILE m6_400mhz.sdc
set_global_assignment -name SEED 1
# clock 使用实际输入，其余窄测试 I/O 可选 virtual pin。核心没有时序例外。
if {$mode eq "virtual"} {
    foreach port {RST_N request_word[*] EN_request RDY_request EN_response response[*] RDY_response faulted RDY_faulted} {
        set_instance_assignment -name VIRTUAL_PIN ON -to $port
    }
}
export_assignments
# 必须走完整 flow：只跑 quartus_map 不能证明引脚/400 MHz 通过。
if {[catch {execute_flow -compile} detail]} {
    project_close
    error "Quartus 完整编译失败，请检查 output_files 报告：$detail"
}
project_close
# 单独生成所有 operating corner 的最差路径和未约束路径报告。
exec quartus_sta -t [file join $root report_timing.tcl] [file join $root $project] >@stdout 2>@stderr
