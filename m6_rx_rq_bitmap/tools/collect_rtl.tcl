#!/usr/bin/env bluetcl
# 从 BSC elaborated 层次收集实际依赖，不依赖硬编码模块清单。
package require utils
if {[llength $argv] != 3} {
    error "用法：collect_rtl.tcl <bdir> <vdir> <top>"
}
lassign $argv bdir vdir top
Bluetcl::flags set -verilog
Bluetcl::flags set -bdir $bdir
Bluetcl::flags set -vdir $vdir
Bluetcl::module load $top
set todo [list $top]
set seen [dict create]
set files [dict create]
while {[llength $todo] != 0} {
    set name [lindex $todo 0]
    set todo [lrange $todo 1 end]
    if {[dict exists $seen $name]} { continue }
    dict set seen $name 1
    set info [Bluetcl::module submods $name]
    if {$name != "Probe"} {
        set found 0
        foreach dir [list $vdir [file join $::env(BLUESPECDIR) Verilog] \
                [file join $::env(BLUESPECDIR) Libraries]] {
            set path [file join $dir "$name.v"]
            if {[file isfile $path]} {
                dict set files [file normalize $path] 1
                set found 1
                break
            }
        }
        if {!$found} { error "找不到 Verilog 依赖：$name" }
    }
    foreach child [concat [lindex $info 1] [lindex $info 2]] {
        lappend todo [lindex $child 1]
    }
}
foreach path [lsort [dict keys $files]] { puts $path }
