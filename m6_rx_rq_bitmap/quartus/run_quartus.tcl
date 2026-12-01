# Usage: quartus_sh -t run_quartus.tcl DEVICE FAMILY ?virtual|physical|core? ?SEED? ?compile-only?
# Virtual pins evaluate the standalone design, not board I/O sign-off.
package require ::quartus::project
package require ::quartus::flow
if {[llength $argv] < 2 || [llength $argv] > 5} {
    error "Expected DEVICE FAMILY ?virtual|physical|core? ?SEED? ?compile-only?"
}
lassign $argv device family mode seed action
if {$mode eq ""} { set mode virtual }
if {$action ni {"" compile-only}} { error "Unknown action" }
if {$seed eq ""} { set seed 1 }
if {![string is integer -strict $seed] || $seed < 1} { error "SEED must be a positive integer" }
if {$mode ni {virtual physical core}} { error "Mode must be virtual, physical or core" }
set root [file dirname [file normalize [info script]]]
cd $root
set project m6_400mhz
project_new $project -overwrite
set_global_assignment -name FAMILY $family
set_global_assignment -name DEVICE $device
set_global_assignment -name TOP_LEVEL_ENTITY mkRxRqQuartusTop
set_global_assignment -name PROJECT_OUTPUT_DIRECTORY output_files
set_global_assignment -name QIP_FILE m6.qip
if {$mode eq "core"} {
    set_global_assignment -name SDC_FILE m6_core_400mhz.sdc
} else {
    set_global_assignment -name SDC_FILE m6_400mhz.sdc
}
set_global_assignment -name SEED $seed
set_global_assignment -name NUM_PARALLEL_PROCESSORS 4
# clock 使用实际输入，其余窄测试 I/O 可选 virtual pin。核心没有时序例外。
if {$mode in {virtual core}} {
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
# Separate invocation preserves the timing-failure exit code for automation.
if {$action ne "compile-only"} {
    exec quartus_sta -t [file join $root report_timing.tcl] [file join $root $project] >@stdout 2>@stderr
}
