#!/usr/bin/env bluetcl
# 单一 top 的 .ba 层次是权威；禁止扫描整个 vdir 后全部打包。

proc find_rtl {module paths} {
    foreach directory $paths {
        set path [file join $directory "$module.v"]
        if {[file isfile $path]} {return [file normalize $path]}
    }
    error "找不到模块 $module 的 .v 文件（搜索目录：$paths）"
}

proc regexp_quote {value} {
    regsub -all {[][\\.^$*+?(){}|]} $value {\\&} result
    return $result
}

# .ba 列出 BSV 层次及直接 primitive，但 primitive 的内部实例没有 .ba。
# 从实际库源码发现这些依赖，不维护 MakeReset/SyncFIFO 等手写映射。
proc primitive_dependencies {path module library_names} {
    set input [open $path r]
    set text [read $input]
    close $input
    regsub -all {(?s)/\*.*?\*/} $text { } text
    regsub -all {//[^\n]*} $text { } text
    set quoted [regexp_quote $module]
    if {![regexp "(?s)\\mmodule\\s+$quoted\\M(.*?)\\mendmodule\\M" $text ignored body]} {
        error "primitive 文件未声明预期模块 $module：$path"
    }
    set dependencies [list]
    foreach candidate $library_names {
        if {$candidate eq $module} {continue}
        set quoted [regexp_quote $candidate]
        set pattern "(^|\\W)$quoted\\s*(#\\s*\\(|\\m\\w+\\s*\\()"
        if {[regexp $pattern $body]} {lappend dependencies $candidate}
    }
    return $dependencies
}

proc collect {bdir vdir top} {
    if {![info exists ::env(BLUESPECDIR)]} {error "必须设置 BLUESPECDIR"}
    set libraries [list [file join $::env(BLUESPECDIR) Verilog] \
        [file join $::env(BLUESPECDIR) Libraries]]
    set library_names [list]
    foreach library $libraries {
        foreach path [glob -nocomplain -directory $library *.v] {
            lappend library_names [file rootname [file tail $path]]
        }
    }
    set library_names [lsort -unique $library_names]
    Bluetcl::flags set -verilog
    Bluetcl::flags set -bdir $bdir
    Bluetcl::flags set -vdir $vdir
    Bluetcl::flags set -p "$bdir:+"
    Bluetcl::module load $top

    set pending [list $top]
    set visited [dict create]
    set paths [list]
    set primitive_queue [list]
    while {[llength $pending]} {
        set module [lindex $pending 0]
        set pending [lrange $pending 1 end]
        if {[dict exists $visited $module]} {continue}
        dict set visited $module 1
        set info [Bluetcl::module submods $module]
        set kind [lindex $info 0]
        switch -- $kind {
            user - no-inline-fn {
                lappend paths [find_rtl $module [list $vdir]]
            }
            primitive {
                # Probe 在 BSC Verilog 后端是观测标记，不产生 RTL 实例。
                if {$module eq "Probe"} {continue}
                lappend paths [find_rtl $module $libraries]
                lappend primitive_queue $module
            }
            import {
                set search [concat [list $vdir $bdir] $libraries \
                    [split [lindex [Bluetcl::flags show p] 1] ":"]]
                lappend paths [find_rtl $module $search]
            }
            default {error "不支持的 Bluetcl 模块类型 $kind：$module"}
        }
        foreach children [lrange $info 1 2] {
            foreach child $children {lappend pending [lindex $child 1]}
        }
    }

    set scanned [dict create]
    while {[llength $primitive_queue]} {
        set module [lindex $primitive_queue 0]
        set primitive_queue [lrange $primitive_queue 1 end]
        if {[dict exists $scanned $module]} {continue}
        dict set scanned $module 1
        set path [find_rtl $module $libraries]
        lappend paths $path
        foreach child [primitive_dependencies $path $module $library_names] {
            lappend primitive_queue $child
        }
    }
    foreach path [lsort -unique $paths] {puts $path}
}

if {[llength $argv] != 3} {
    puts stderr "用法：bluetcl collect_rtl.tcl <bdir> <vdir> <top>"
    exit 2
}
if {[catch {collect {*}$argv} message]} {
    puts stderr "RTL 收集失败：$message"
    exit 1
}
