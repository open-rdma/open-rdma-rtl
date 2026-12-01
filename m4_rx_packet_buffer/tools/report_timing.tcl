package require ::quartus::project
package require ::quartus::sta

if {$argc != 1} {
    puts stderr "用法: quartus_sta -t report_timing.tcl <project-path-without-extension>"
    exit 2
}
set project [file normalize [lindex $argv 0]]
set work [file dirname $project]
set report_dir [file join $work timing_reports]
file mkdir $report_dir
set failed [catch {
    project_open $project
    create_timing_netlist
    read_sdc
    update_timing_netlist
    set clocks [get_clocks m4_clk]
    if {[get_collection_size $clocks] != 1} { error "缺少唯一的 m4_clk 约束" }
    foreach_in_collection clock $clocks {
        if {abs([get_clock_info $clock -period] - 2.5) > 0.00001} {
            error "m4_clk 不是 2.500 ns"
        }
    }
    report_clocks -file [file join $report_dir clocks.rpt]
    check_timing -include {no_clock multiple_clock generated_clock loops unsupported_latches no_input_delay no_output_delay partial_input_delay partial_output_delay io_min_max_delay_consistency} \
        -file [file join $report_dir check_timing.rpt]
    report_ucp -file [file join $report_dir unconstrained_paths.rpt]
    set summary [open [file join $report_dir summary.txt] w]
    puts $summary "M4 post-fit，clock=2.500 ns；I/O budget 见工程 SDC。"
    set index 0
    set violations 0
    foreach_in_collection op [get_available_operating_conditions -all] {
        set_operating_conditions $op
        update_timing_netlist
        incr index
        report_clock_fmax_summary -file [file join $report_dir corner_${index}_fmax.rpt]
        foreach kind {setup hold recovery removal} {
            report_timing -$kind -npaths 20 -detail full_path \
                -file [file join $report_dir corner_${index}_${kind}.rpt]
            set paths [get_timing_paths -$kind -npaths 1]
            set count [get_collection_size $paths]
            if {$kind eq "setup" && $count == 0} { error "没有 setup path，不能验证 400 MHz" }
            if {$count == 0} {
                puts $summary "corner=$index $kind: N/A（没有此类路径）"
            }
            foreach_in_collection path $paths {
                set slack [get_path_info $path -slack]
                puts $summary "corner=$index $kind worst_slack_ns=$slack"
                if {$slack < 0.0} { incr violations }
            }
        }
    }
    if {$index == 0} { error "没有可分析的 operating condition" }
    puts $summary "必须人工确认 check_timing.rpt、unconstrained_paths.rpt 无异常，且 Fitter 使用硬 RAM、四 lane 均保留。"
    close $summary
    delete_timing_netlist
    project_close
    if {$violations > 0} { error "发现 $violations 个 corner/check 负 slack，未通过 400 MHz 时序检查" }
} message options]
if {$failed} {
    puts stderr $message
    if {[dict exists $options -errorinfo]} { puts stderr [dict get $options -errorinfo] }
    exit 1
}
puts "多角落 slack 检查完成: $report_dir；还须核对未约束路径、RAM 映射和 Fitter 资源。"
