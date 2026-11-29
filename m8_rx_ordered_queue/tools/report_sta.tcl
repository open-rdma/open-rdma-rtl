# 在 full compile 后运行：quartus_sta -t tools/report_sta.tcl work virtual|physical
package require ::quartus::project
package require ::quartus::sta
if {$argc != 2} { error "用法: report_sta.tcl work virtual|physical" }
lassign $argv work mode
if {$mode ni {virtual physical}} { error "无效模式" }
cd [file normalize $work]
project_open m8
create_timing_netlist
read_sdc
update_timing_netlist
file mkdir reports
report_clocks -file reports/clocks.rpt
report_ucp -file reports/unconstrained.rpt
check_timing -file reports/check_timing.rpt
foreach kind {setup hold recovery removal} {
    report_timing -$kind -npaths 20 -detail full_path -file reports/$kind.rpt
}

# 仅评估真实存在的核心寄存器间路径；空集合不能误报为通过。
set clocks [get_clocks m8_clk]
if {[get_collection_size $clocks] != 1} { error "必须存在唯一的 m8_clk" }
foreach_in_collection clock $clocks {
    if {abs([get_clock_info -period $clock] - 2.500) > 0.0001} {
        error "m8_clk 不是 2.500 ns，不能作为 400 MHz 验收"
    }
}
set summary [open reports/core_slack.txt w]
puts $summary "M8 400 MHz post-fit，模式=$mode"
set bad 0
foreach kind {setup hold} {
    set paths [get_timing_paths -$kind -npaths 1 -from_clock $clocks -to_clock $clocks]
    if {[get_collection_size $paths] == 0} {
        puts $summary "$kind: 未找到路径，结果无效"
        set bad 1
    } else {
        foreach_in_collection path $paths {
            set slack [get_path_info -slack $path]
            puts $summary "$kind worst slack: $slack ns"
            if {$slack < 0} { set bad 1 }
        }
    }
}
puts $summary "必须同时阅读所有 corner 的标准 sta.rpt、unconstrained.rpt 和 recovery/removal 报告。"
if {$mode eq "virtual"} {
    puts $summary "测试数据口使用 virtual pin；未验证真实 pin/I/O/异步复位释放，不能据此作板级通过结论。"
} else {
    puts $summary "physical 模式仍需人工确认板卡约束覆盖全部 I/O，且所有 corner 无负 slack。"
}
close $summary
delete_timing_netlist
project_close
if {$bad} { error "核心 setup/hold 未通过或无有效路径，见 reports/" }
puts "当前 timing corner 的核心 setup/hold 无负 slack；其余验收见 reports/ 与 output_files/m8.sta.rpt。"
