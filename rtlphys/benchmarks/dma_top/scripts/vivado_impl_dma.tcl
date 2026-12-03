# Vivado implementation of dma_top (reference for the rtlq / rtlphys comparison).
# vivado -mode batch -source validation/vivado_impl_dma.tcl -tclargs <outdir> <period_ns> <threads>
set outdir [lindex $argv 0]
set period [lindex $argv 1]
set threads [lindex $argv 2]
set part xc7vx485tffg1761-2
set_param general.maxThreads $threads
file mkdir $outdir
set root [file normalize [file join [file dirname [info script]] ..]]
set flist [file join $root RTL filelists dma_top.f]
set fdir [file dirname $flist]
set files {}
set incs {}
foreach line [split [read [open $flist]] "\n"] {
  set line [string trim $line]
  if {$line eq "" || [string match "//*" $line]} continue
  if {[string match "+incdir+*" $line]} { lappend incs [file normalize [file join $fdir [string range $line 8 end]]]; continue }
  lappend files [file normalize [file join $fdir $line]]
}
create_project -in_memory -part $part
foreach f $files { read_verilog -sv $f }
set xdc [file join $outdir dma_top.xdc]
set fh [open $xdc w]
puts $fh "create_clock -period $period -name clk \[get_ports clk\]"
close $fh
read_xdc -mode out_of_context $xdc

set T {}
proc step {name script} {
  upvar T T
  set t0 [clock milliseconds]
  uplevel 1 $script
  lappend T $name [expr {([clock milliseconds] - $t0) / 1000.0}]
}
step synth  { synth_design -top dma_top -part $part -mode out_of_context -flatten_hierarchy rebuilt -include_dirs $incs }
step opt    { opt_design }
step place  { place_design }
step physopt { phys_opt_design }
step route  { route_design }

report_timing_summary -file [file join $outdir timing_summary.rpt]
report_timing -max_paths 50 -nworst 1 -sort_by slack -path_type full -file [file join $outdir paths.rpt]
report_utilization -file [file join $outdir util.rpt]
report_design_analysis -congestion -file [file join $outdir congestion.rpt]
report_design_analysis -complexity -file [file join $outdir complexity.rpt]
set fh [open [file join $outdir endpoints.tsv] w]
foreach p [get_timing_paths -max_paths 30000 -nworst 1 -setup] {
  puts $fh "[get_property ENDPOINT_PIN $p]\t[get_property STARTPOINT_PIN $p]\t[get_property SLACK $p]\t[get_property REQUIREMENT $p]\t[get_property DATAPATH_DELAY $p]\t[get_property LOGIC_LEVELS $p]"
}
close $fh
# cell locations of the flip-flops (for congestion attribution)
set fh [open [file join $outdir ff_sites.tsv] w]
foreach c [get_cells -hier -filter {PRIMITIVE_GROUP == REGISTER}] {
  set s [get_property LOC $c]
  puts $fh "$c\t$s"
}
close $fh
set p [lindex [get_timing_paths -max_paths 1 -nworst 1 -setup] 0]
set fh [open [file join $outdir result.json] w]
set ts ""
foreach {k v} $T { append ts "\"$k\": $v, " }
puts $fh "{\"period_ns\": $period, \"threads\": $threads, \"slack\": [get_property SLACK $p], \"datapath_delay\": [get_property DATAPATH_DELAY $p], \"logic_levels\": [get_property LOGIC_LEVELS $p], \"startpoint\": \"[get_property STARTPOINT_PIN $p]\", \"endpoint\": \"[get_property ENDPOINT_PIN $p]\", \"runtime_s\": {${ts}\"_\": 0}}"
close $fh
exit
