package require ::quartus::project

if {$argc < 4 || $argc > 5} {
    puts stderr "usage: project.tcl <bundle-dir> <work-dir> <family> <device> ?virtual|physical?"
    exit 2
}
set bundle [file normalize [lindex $argv 0]]
set work [file normalize [lindex $argv 1]]
set family [lindex $argv 2]
set device [lindex $argv 3]
set mode virtual
if {$argc == 5} { set mode [lindex $argv 4] }
if {$mode ni {virtual physical}} { error "IO mode 必须是 virtual 或 physical" }
if {![file isfile [file join $bundle m5_timing.qip]]} {
    error "M5 bundle 不完整: $bundle"
}
file mkdir $work
cd $work
project_new m5_timing -overwrite
set_global_assignment -name FAMILY $family
set_global_assignment -name DEVICE $device
set_global_assignment -name TOP_LEVEL_ENTITY mkRxPacketParserTimingTop
set_global_assignment -name PROJECT_OUTPUT_DIRECTORY output_files
set_global_assignment -name NUM_PARALLEL_PROCESSORS 8
set_global_assignment -name QIP_FILE [file join $bundle m5_timing.qip]
if {$mode eq "virtual"} {
    set_global_assignment -name SDC_FILE [file join $bundle m5_ip_timing.sdc]
    set_instance_assignment -name PRESERVE_REGISTER ON -to {submitted[0]}
} else {
    set_global_assignment -name SDC_FILE [file join $bundle m5_timing.sdc]
}
# CLK 保留真实时钟引脚；virtual 模式只去掉数据 GPIO pad，不添加时序例外。
if {$mode eq "virtual"} {
    foreach port {RST_N command_* EN_command RDY_command response_* RDY_response_* EN_response_deq} {
        set_instance_assignment -name VIRTUAL_PIN ON -to $port
    }
} else {
    # 真实板卡必须替换 I/O standard、pinout 和接口 delay。
    set_instance_assignment -name IO_STANDARD "1.2 V" -to *
}
export_assignments
project_close
puts "已生成 $work/m5_timing.qpf；IO mode=$mode，不是板卡下载工程。"
