package require ::quartus::project
package require ::quartus::flow
if {$argc < 7 || $argc > 8} { error "Usage: <bundle> <fresh-project-dir> <family> <device> <target-mhz> <seed> <project|compile> ?fit-margin-ns?" }
lassign $argv bundle work family device mhz seed mode fit_margin
if {$fit_margin eq ""} { set fit_margin 0 }
set real_period [expr {floor(1000000.0/$mhz + 1.0e-9)/1000.0}]
if {![string is double -strict $fit_margin] || $fit_margin < 0 || $fit_margin >= $real_period} { error "Invalid fitter margin" }
set fit_period [format %.3f [expr {floor(($real_period-$fit_margin)*1000.0 + 1.0e-9)/1000.0}]]
if {$fit_period <= 0} { error "Fitter period must remain positive at 1 ps resolution" }
set bundle [file normalize $bundle]
set work [file normalize $work]
set script_dir [file dirname [file normalize [info script]]]
if {$mode ni {project compile} || $mhz <= 0 || $family eq "" || $device eq ""} { error "Invalid arguments" }
if {[file exists $work]} { error "Refusing existing project directory: $work" }
if {![file isfile [file join $bundle manifest.json]]} { error "Missing RTL manifest" }
file mkdir $work
set fd [open [file join $script_dir .. quartus retx_core.sdc] r]
set constraints [read $fd]
close $fd
set fd [open [file join $work retx_core.sdc] w]
puts $fd "create_clock -name retx_clk -period [format %.9f [expr {1000.0 / $mhz}]] \[get_ports CLK\]"
puts $fd $constraints
close $fd
set fd [open [file join $work retx_core_fit.sdc] w]
puts $fd "create_clock -name retx_clk -period $fit_period \[get_ports CLK\]"
puts $fd $constraints
close $fd
cd $work
project_new retx_core
set_global_assignment -name FAMILY $family
set_global_assignment -name DEVICE $device
set_global_assignment -name TOP_LEVEL_ENTITY retx_core_benchmark
set_global_assignment -name PROJECT_OUTPUT_DIRECTORY output_files
set_global_assignment -name NUM_PARALLEL_PROCESSORS 4
set_global_assignment -name OPTIMIZATION_MODE "HIGH PERFORMANCE EFFORT"
set_global_assignment -name SEED $seed
# Local reset replicas keep synchronous reset paths timed without extra latency.
set_instance_assignment -name MAX_FANOUT 32 -to reset_n_q
set_instance_assignment -name ALLOW_REGISTER_RETIMING OFF -to reset_n_q
# Both snapshot bridges may be legally retimed by Hyper-Retimer.
# Only data bypass registers are exempt from power-up initialization preservation.
set_instance_assignment -name IGNORE_REGISTER_POWER_UP_INITIALIZATION ON -to {*core|state|snapHdrQ|arr_rtl_0_bypass[*]}
# Preserve intentional timing cuts instead of moving their registers through CAMs.
foreach pattern {*core|state|reserveWindowOk *core|state|reserveRecordOk *core|state|reserveBanks* *core|state|reserveRec* *core|state|sentHitMask* *core|state|sentMatch* *core|state|admissionHitMask* *core|state|admissionMatch* *core|state|admissionBanks* *core|state|admissionJournal* *core|state|snapshotHoleCounts* *core|state|snapshotSackMaps* *core|state|scanBanks* *core|state|scanJournal* *core|state|feedbackEvent* *core|state|feedbackOffsets* *core|state|feedbackMatches* *core|state|feedbackCumulative* *core|state|feedbackSacked* *core|state|releaseIndex* *core|state|releaseBanks* *core|state|releaseRecord* *core|state|reserveQp* *core|state|reserveAccept* *core|state|reserveReject* *core|state|feedbackFront* *core|state|*Q_head* *core|state|reservePhase* *core|state|feedbackPhase* *core|state|snapshotPhase* *core|state|admissionPhase* *core|state|releasePhase* *core|state|scanPhase* *core|state|sentPending* *core|state|sentCompared* *core|state|sentMatched* *core|state|admissionGrant* *core|state|admissionQpOk* *core|state|admissionPsnOk* *core|state|admissionRecordOk* *core|state|sentCommitReady* *core|state|sentCommitHit* *core|state|snapshotRequest* *core|state|snapshotQpFound* *core|state|wqeResponse* *core|state|reserveGrant* *core|state|qps* *core|state|recordsAllocated* *core|state|journalsAllocated* *core|state|reserveSlot* *core|state|journalWriteMask* *core|state|journalWriteData* *core|state|snapshotQpMatch*} {
    set_instance_assignment -name ALLOW_REGISTER_RETIMING OFF -to $pattern
}
# Duplicate high-fanout controls locally without changing clocks or timing exceptions.
foreach pattern {*core|state|reserveAccept* *core|state|reserveReject* *core|state|reservePhase* *core|state|feedbackFrontValid* *core|state|feedbackPhase* *core|state|scanJournalValid* *core|state|releasePhase* *core|state|admissionQpOk* *core|state|admissionPsnOk* *core|state|admissionRecordOk* *core|state|sentPending* *core|state|sentCommitReady* *core|state|snapshotQpFound* *core|state|journalWriteMask*} {
    set_instance_assignment -name MAX_FANOUT 32 -to $pattern
}
foreach pattern {*core|state|scanIndex* *core|state|admissionMatch*} {
    set_instance_assignment -name MAX_FANOUT 128 -to $pattern
}
# Small three-entry ingress backlogs are intentionally register-based.
foreach pattern {*core|state|wqeQ_backlog* *core|state|resQ_backlog* *core|state|snapReqQ_backlog* *core|state|admQ_backlog*} {
    set_instance_assignment -name AUTO_RAM_RECOGNITION OFF -to $pattern
}
set_global_assignment -name QIP_FILE [file join $bundle retx.qip]
if {$fit_margin > 0 && $mode eq "compile"} {
    set_global_assignment -name SDC_FILE retx_core_fit.sdc
} else {
    set_global_assignment -name SDC_FILE retx_core.sdc
}
set_instance_assignment -name VIRTUAL_PIN ON -to *
set_instance_assignment -name VIRTUAL_PIN OFF -to CLK
export_assignments
if {$mode eq "compile"} {
    execute_module -tool syn
    execute_module -tool fit
    # Placement uses a tighter budget; final STA and GUI use the real target clock.
    if {$fit_margin > 0} {
        remove_all_global_assignments -name SDC_FILE
        set_global_assignment -name SDC_FILE retx_core.sdc
        export_assignments
    }
    execute_module -tool sta
}
project_close
