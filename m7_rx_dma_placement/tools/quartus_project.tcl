# 用法：quartus_sh -t quartus_project.tcl <bundle> <workdir> <family> <device> <create|synth|compile> ?sdc?
# 只做独立器件评估：没有 location、板级 I/O standard 或开发板约束。
package require ::quartus::project
package require ::quartus::flow

set arguments $::quartus(args)
if {[llength $arguments] ni {5 6}} {
    puts stderr "用法：quartus_sh -t [info script] <bundle> <workdir> <family> <device> <create|synth|compile> ?sdc?"
    exit 2
}
lassign $arguments bundle workdir family device stage sdc
if {[string trim $family] eq "" || [string trim $device] eq ""} {
    puts stderr "family 和 device 必须显式指定，脚本没有默认器件。"
    exit 2
}
if {$stage ni {create synth compile}} {
    puts stderr "未知阶段 $stage，必须是 create、synth 或 compile。"
    exit 2
}
set bundle [file normalize $bundle]
set workdir [file normalize $workdir]
set qip [file join $bundle m7.qip]
if {$sdc eq ""} {
    set sdc [file join [file dirname [file dirname [file normalize [info script]]]] \
        quartus m7_400mhz.sdc]
} else {
    set sdc [file normalize $sdc]
}
foreach path [list $qip $sdc [file join $bundle rtl mkM7QuartusTop.v]] {
    if {![file isfile $path]} {
        puts stderr "缺少工程输入文件：$path"
        exit 2
    }
}

set original_dir [pwd]
set opened 0
set project_name m7_quartus
set failed [catch {
    if {[file exists $workdir] && [llength [glob -nocomplain -directory $workdir *]] > 0} {
        error "Refusing to overwrite a nonempty Quartus work directory: $workdir"
    }
    file mkdir $workdir
    file copy $sdc [file join $workdir m7_400mhz.sdc]
    cd $workdir
    project_new $project_name
    set opened 1
    set_global_assignment -name FAMILY $family
    set_global_assignment -name DEVICE $device
    set_global_assignment -name TOP_LEVEL_ENTITY mkM7QuartusTop
    set_global_assignment -name PROJECT_OUTPUT_DIRECTORY output_files
    set_global_assignment -name NUM_PARALLEL_PROCESSORS 8
    set_global_assignment -name QIP_FILE $qip
    set_global_assignment -name SDC_FILE m7_400mhz.sdc
    export_assignments

    switch -- $stage {
        create {
            puts "已生成 QPF/QSF；没有执行综合、Fitter 或 STA。"
        }
        synth {
            # 已用 Quartus Pro 25.1 的 execute_module 帮助核对 syn 选项。
            execute_module -tool syn
            puts "Analysis & Synthesis 已执行；这不是 post-fit 时序通过。"
        }
        compile {
            execute_flow -compile
            puts "完整编译已执行；时序验收还需运行 tools/report_timing.tcl。"
        }
    }
} message options]
if {$opened && [is_project_open]} {catch {project_close}}
cd $original_dir
if {$failed} {
    puts stderr "Quartus $stage 失败：$message"
    if {[dict exists $options -errorinfo]} {puts stderr [dict get $options -errorinfo]}
    exit 1
}
puts "工程：[file join $workdir ${project_name}.qpf]"
puts "仅供独立评估；未分配物理引脚或板级约束，不能据此声称板级可用。"
