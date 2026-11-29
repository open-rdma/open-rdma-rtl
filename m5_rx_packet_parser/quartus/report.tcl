package require ::quartus::project
package require ::quartus::sta

proc read_report {path} {
    set fd [open $path r]
    set text [read $fd]
    close $fd
    return $text
}

if {$argc != 1} { error "usage: report.tcl <project>" }
project_open [lindex $argv 0]
create_timing_netlist
read_sdc
set clocks 0
foreach_in_collection clock [get_clocks m5_clk] {
    incr clocks
    if {abs([get_clock_info $clock -period] - 2.500) > 0.0001} {
        error "m5_clk 周期不是 2.500 ns，不能作为 400 MHz 签核。"
    }
}
if {$clocks != 1} { error "必须且只能找到一个 m5_clk。" }
file mkdir reports
report_clocks -file reports/clocks.rpt
report_sdc -file reports/applied_constraints.rpt
set summary [open reports/slack_summary.tsv w]
puts $summary "corner\tcheck\tworst_slack_ns"
set failed 0
set setup_seen 0
set index 0
foreach_in_collection op [get_available_operating_conditions] {
    set_operating_conditions $op
    update_timing_netlist
    set name [get_operating_conditions_info $op -display_name]
    set prefix "reports/corner${index}"
    set checks {hold removal}
    if {![get_operating_conditions_info $op -is_hold_only]} {
        lappend checks setup recovery
        report_clock_fmax_summary -file ${prefix}_fmax.rpt
        # 仅用于定位；签核仍使用下面不加 from/to 过滤的完整路径集合。
        report_timing -setup -from [all_registers] -to [all_registers] -npaths 20 -detail full_path -file ${prefix}_internal_setup.rpt
        report_timing -setup -from [get_registers {*parser*}] -to [get_registers {*parser*}] -npaths 20 -detail full_path -file ${prefix}_parser_setup.rpt
    }
    foreach check $checks {
        report_timing -$check -npaths 20 -detail full_path -file ${prefix}_${check}.rpt
        foreach_in_collection path [get_timing_paths -$check -npaths 1] {
            set slack [get_path_info $path -slack]
            puts $summary "$name\t$check\t$slack"
            if {$check eq "setup"} { set setup_seen 1 }
            if {$slack < 0} { set failed 1 }
        }
    }
    report_min_pulse_width -file ${prefix}_pulse_width.rpt
    set pulse [read_report ${prefix}_pulse_width.rpt]
    if {![regexp {Worst case slack is (-?[0-9.]+)} $pulse -> slack]} {
        error "不能解析 minimum pulse width 报告：${prefix}_pulse_width.rpt"
    }
    puts $summary "$name\tpulse_width\t$slack"
    if {$slack < 0} { set failed 1 }

    report_ucp -file ${prefix}_unconstrained.rpt
    check_timing -include {no_clock multiple_clock no_input_delay no_output_delay partial_input_delay partial_output_delay loops} -file ${prefix}_check_timing.rpt
    # 对已知报告表格做 fail-closed 校验；工具版本改变格式时不得静默放行。
    set rows 0
    foreach line [split [read_report ${prefix}_check_timing.rpt] \n] {
        if {[regexp {^;\s*(no_clock|multiple_clock|no_input_delay|no_output_delay|partial_input_delay|partial_output_delay|loops)\s*;\s*([0-9]+)\s*;} $line -> check count]} {
            incr rows
            if {$count != 0} { set failed 1 }
        }
    }
    if {$rows != 7} { error "不能解析 Check Timing 汇总：${prefix}_check_timing.rpt" }
    set rows 0
    foreach line [split [read_report ${prefix}_unconstrained.rpt] \n] {
        if {[regexp {^;\s*[^;]+;\s*([0-9]+)\s*;\s*([0-9]+)\s*;} $line -> setup hold]} {
            incr rows
            if {$setup != 0 || $hold != 0} { set failed 1 }
        }
    }
    if {$rows != 6} { error "不能解析未约束路径汇总：${prefix}_unconstrained.rpt" }
    incr index
}
close $summary
delete_timing_netlist
project_close
if {!$setup_seen} { error "没有可分析的 setup 路径；不能作为 400 MHz 通过证据。" }
if {$failed} { error "存在负 slack 或约束遗漏，查看 reports/ 的逐 corner 报告。" }
puts "已分析 $index 个 operating conditions；完整路径时序、pulse width 与约束完整性门禁通过。"
