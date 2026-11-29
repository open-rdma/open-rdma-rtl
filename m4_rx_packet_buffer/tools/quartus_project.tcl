package require ::quartus::project
package require ::quartus::flow

if {$argc != 5} {
    puts stderr "用法: quartus_project.tcl <bundle> <work-dir> <family> <device> <project|synth|compile>"
    exit 2
}
lassign $argv bundle work family device mode
if {$family eq "" || $device eq "" || $mode ni {project synth compile}} {
    puts stderr "必须指定完整 family/device 和有效 mode。"
    exit 2
}
set bundle [file normalize $bundle]
set work [file normalize $work]
set script_dir [file dirname [file normalize [info script]]]
set source_sdc [file join $script_dir .. quartus m4_400mhz.sdc]
set qip [file join $bundle m4.qip]
if {![file isfile $qip] || ![file isfile [file join $bundle manifest.json]]} {
    puts stderr "缺少 M4 RTL bundle，请先运行 make quartus-rtl。"
    exit 2
}
set marker [file join $work .m4_generated]
if {[file exists $work] && [llength [glob -nocomplain -directory $work *]] > 0 && ![file isfile $marker]} {
    puts stderr "拒绝覆盖非 M4 生成目录: $work"
    exit 2
}
file mkdir $work
set original [pwd]
set opened 0
set failed [catch {
    cd $work
    set marker_fd [open $marker w]
    puts $marker_fd "M4 独立时序测试工程，不是板卡下载工程。"
    close $marker_fd
    project_new m4_400mhz -overwrite
    set opened 1
    set_global_assignment -name FAMILY $family
    set_global_assignment -name DEVICE $device
    set_global_assignment -name TOP_LEVEL_ENTITY mkRxPacketBufferQuartus
    set_global_assignment -name PROJECT_OUTPUT_DIRECTORY output_files
    set_global_assignment -name NUM_PARALLEL_PROCESSORS ALL
    set_global_assignment -name QIP_FILE $qip
    # 保留已有 SDC，允许用户调整真实 I/O budget，不在重编译时静默覆盖。
    if {![file exists m4_400mhz.sdc]} {
        file copy $source_sdc m4_400mhz.sdc
    }
    set_global_assignment -name SDC_FILE m4_400mhz.sdc
    export_assignments
    if {$mode eq "synth"} {
        execute_module -tool syn
    } elseif {$mode eq "compile"} {
        execute_flow -compile
    }
} message options]
if {$opened && [is_project_open]} { project_close }
cd $original
if {$failed} {
    puts stderr $message
    if {[dict exists $options -errorinfo]} { puts stderr [dict get $options -errorinfo] }
    exit 1
}
puts "M4 工程已生成: [file join $work m4_400mhz.qpf]"
if {$mode eq "synth"} {
    puts "仅完成 Analysis & Synthesis；没有 Fitter/TimeQuest 结论。"
} elseif {$mode eq "compile"} {
    puts "完整编译结束；还须核对多角落时序、未约束路径与 RAM 映射，不能仅凭编译成功判定 400 MHz。"
}
