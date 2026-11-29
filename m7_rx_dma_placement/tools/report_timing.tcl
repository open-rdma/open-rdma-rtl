# 用法：quartus_sta -t report_timing.tcl <project.qpf 或不带扩展名的工程路径>
# 只分析完整 post-fit 网表，绝不把 post-synthesis 估计冒充 400 MHz 验收。
# 返回码：0=自动检查未发现违例；1=负 slack/关键未约束路径；2=执行失败；
#         3=存在无法自动判定的项目，必须人工确认，不能当作 PASS。
package require ::quartus::project
package require ::quartus::sta
package require ::quartus::report

proc note {text} {
    puts $text
    puts $::summary $text
    flush $::summary
}

proc needs_review {text} {
    set ::review 1
    note "待人工确认：$text"
}

proc analyze_corner {label directory} {
    note "\n=== $label ==="
    # get_timing_paths 返回有类型的 collection；不能把 report_timing 的返回值当 slack。
    foreach kind {setup hold recovery removal} {
        set report [file join $directory ${label}_${kind}.rpt]
        if {[catch {
            report_timing -$kind -npaths 20 -detail full_path -file $report
            set paths [get_timing_paths -$kind -npaths 1]
            set count [get_collection_size $paths]
            if {$count == 0} {
                if {$kind in {recovery removal}} {
                    note "$kind：没有可分析路径（同步 RST_N 时可以不适用，不记为 PASS）。"
                } else {
                    needs_review "$label / $kind 没有可分析路径。"
                }
            } else {
                foreach_in_collection path $paths {
                    set slack [get_path_info -slack $path]
                    if {![string is double -strict $slack]} {
                        needs_review "$label / $kind 的 slack 不是数值：$slack"
                    } else {
                        note "$kind 最差 slack = $slack ns；报告：$report"
                        if {$slack < 0.0} {set ::violation 1}
                    }
                }
            }
        } message]} {needs_review "$label / $kind 分析失败：$message"}
    }
}

proc check_unconstrained {directory} {
    set report [file join $directory unconstrained.rpt]
    # 以下 summary 表格位置已核对 Quartus 25.1 自带 qsta_helper.tcl。
    # 找不到表格或数值时 fail-closed，不凭命令成功退出推断没有未约束路径。
    if {[catch {
        report_ucp -panel_name {M7 Unconstrained Paths} -file $report
        set id [get_report_panel_id {M7 Unconstrained Paths||Unconstrained Paths Summary}]
        if {$id < 0} {error "未找到 Unconstrained Paths Summary 表格"}
        set rows [get_number_of_rows -id $id]
        if {$rows < 2} {error "未约束 summary 没有数据行"}
        set total 0
        for {set row 1} {$row < $rows} {incr row} {
            set values [get_report_panel_row -id $id -row $row]
            note "未约束 summary：$values"
            foreach column {1 2} {
                set value [string map {, ""} [lindex $values $column]]
                if {![string is integer -strict $value] || $value < 0} {
                    error "未识别的未约束路径计数：$values"
                }
                incr total $value
            }
        }
        note "关键 setup/hold 未约束路径总数：$total；报告：$report"
        if {$total > 0} {set ::violation 1}
    } message]} {needs_review "未约束路径自动判定失败：$message；检查 $report"}

    set checks {no_clock multiple_clock generated_clock no_input_delay no_output_delay
        partial_input_delay partial_output_delay io_min_max_delay_consistency
        loops latches uncertainty}
    set report [file join $directory check_timing.rpt]
    if {[catch {
        check_timing -include $checks -panel_name {M7 Check Timing} -file $report
    } message]} {
        needs_review "check_timing 执行失败：$message"
    } else {
        # check_timing 的 TCL_OK 只代表报告命令执行成功，并非零违例。
        # 不猜测不同器件/版本的报告字段；保留标准报告供人工确认。
        needs_review "check_timing 已执行，但未自动解释其文本语义：$report"
    }
}

set arguments $::quartus(args)
if {[llength $arguments] != 1} {
    puts stderr "用法：quartus_sta -t [info script] <project.qpf 或工程路径>"
    exit 2
}
set project [file normalize [lindex $arguments 0]]
if {[string equal -nocase [file extension $project] .qpf]} {set project [file rootname $project]}
if {![file isfile ${project}.qpf]} {
    puts stderr "工程 QPF 不存在：${project}.qpf"
    exit 2
}
set directory [file join [file dirname $project] timing_reports]
file mkdir $directory
set summary [open [file join $directory summary.txt] w]
fconfigure $summary -encoding utf-8
set violation 0
set review 0
set opened 0
set netlist 0
set original_dir [pwd]
set failed [catch {
    cd [file dirname $project]
    project_open [file tail $project]
    set opened 1
    create_timing_netlist
    set netlist 1
    read_sdc
    update_timing_netlist
    note "工程：${project}.qpf"
    note "仅对当前器件和约束做独立 post-fit 评估，不代表板级 sign-off。"
    note "默认 operating conditions：[get_operating_conditions]"
    analyze_corner default $directory
    check_unconstrained $directory

    if {[catch {set corners [get_available_operating_conditions]} message]} {
        needs_review "无法枚举器件可用 corner：$message"
    } else {
        set index 0
        foreach_in_collection corner $corners {
            incr index
            if {[catch {
                set_operating_conditions $corner
                update_timing_netlist
            } message]} {
                needs_review "corner $index 无法切换：$message"
                continue
            }
            note "corner $index operating conditions：[get_operating_conditions]"
            analyze_corner corner_$index $directory
        }
        if {$index == 0} {needs_review "器件没有返回可枚举的 operating conditions。"}
        note "已尝试全部 $index 个器件可用分析 corner。"
    }
} message options]
if {$netlist} {catch {delete_timing_netlist}}
if {$opened && [is_project_open]} {catch {project_close}}
cd $original_dir
if {$failed} {
    note "执行失败：$message"
    if {[dict exists $options -errorinfo]} {note [dict get $options -errorinfo]}
    set status 2
} elseif {$violation} {
    note "FAIL：发现负 slack 或关键未约束路径。"
    set status 1
} elseif {$review} {
    note "待人工确认：不能据此声称时序 PASS。"
    set status 3
} else {
    note "自动检查未发现违例；这不是板级 sign-off。"
    set status 0
}
close $summary
puts "文本报告：[file join $directory summary.txt]；退出码 $status"
exit $status
