# Quartus Pro 工程生成/完整编译入口；不预选器件。
package require ::quartus::project
package require ::quartus::flow

if {$argc != 9} {
    puts stderr "用法: quartus_project.tcl bundle work family device virtual|physical create|compile board.qsf board.sdc seed"
    exit 2
}
lassign $argv bundle work family device mode action board_qsf board_sdc seed
set bundle [file normalize $bundle]
set work [file normalize $work]
set here [file dirname [file normalize [info script]]]
set qip [file join $bundle rx_ordered_queue.qip]
if {$family eq "" || $device eq "" || ![file isfile $qip]} {
    error "必须提供 FAMILY/DEVICE 和有效的 M8 RTL bundle"
}
if {$mode ni {virtual physical} || $action ni {create compile}} {
    error "无效的约束模式或操作"
}
if {$mode eq "physical"} {
    if {![file isfile $board_qsf] || ![file isfile $board_sdc]} {
        error "physical 模式必须提供真实板卡 BOARD_QSF 与 BOARD_SDC"
    }
    set board_qsf [file normalize $board_qsf]
    set board_sdc [file normalize $board_sdc]
}
file mkdir $work
cd $work
# 仅更新固定的自动生成工程，不覆盖用户命名的工程。
if {[file exists m8.qpf] && ![file exists .m8-generated-project]} {
    error "拒绝覆盖非本脚本创建的 m8.qpf"
}
set marker [open .m8-generated-project w]
puts $marker "M8 自动生成的 Quartus 工程"
close $marker
project_new m8 -overwrite
set_global_assignment -name FAMILY $family
set_global_assignment -name DEVICE $device
set_global_assignment -name TOP_LEVEL_ENTITY mkRxOrderedQueueSynth
set_global_assignment -name PROJECT_OUTPUT_DIRECTORY output_files
set_global_assignment -name SEED $seed
set_global_assignment -name NUM_PARALLEL_PROCESSORS 8
set_global_assignment -name QIP_FILE $qip
# Freeze constraints with the project so later source edits cannot alter a run.
file copy -force [file join $here .. quartus m8_400mhz.sdc] m8_400mhz.sdc
if {$mode eq "virtual"} {
    file copy -force [file join $here .. quartus m8_core_400mhz.sdc] m8_core_400mhz.sdc
    set_global_assignment -name SDC_FILE m8_core_400mhz.sdc
    # 仅把测试数据口虚拟化，保留真实的 CLK/RST_N；不切断核心时序路径。
    foreach port {cmd_valid cmd_ready rsp_valid rsp_ready faulted} {
        set_instance_assignment -name VIRTUAL_PIN ON -to $port
    }
    for {set bit 0} {$bit < 32} {incr bit} {
        foreach bus {cmd_data rsp_data} {
            set_instance_assignment -name VIRTUAL_PIN ON -to [format {%s[%d]} $bus $bit]
        }
    }
} else {
    set_global_assignment -name SDC_FILE m8_400mhz.sdc
    source $board_qsf
    set_global_assignment -name SDC_FILE $board_sdc
}
export_assignments
if {$action eq "compile"} {
    # Pro 25.1 的 compile 流程自动调用 syn、fit、sta；不调用已移除的 map。
    execute_flow -compile
}
project_close
puts "M8 工程: [file join $work m8.qpf]，模式=$mode；目标=400 MHz"
if {$mode eq "virtual"} {
    puts "注意：virtual 只用于核心评估，未约束的测试 I/O 不属于板级验收。"
}
