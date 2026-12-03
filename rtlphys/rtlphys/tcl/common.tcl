# Shared helpers for the rtlphys OpenROAD steps.  Variables come from the generated
# header: lefs, libs, top, sdc, rc_tcl, dont_use, ...
# Results are printed between "@@RP <tag>" / "@@RP_END" markers and parsed by Python.

proc rp_load_libs {} {
  global lefs libs
  foreach l $lefs { read_lef $l }
  foreach l $libs { read_liberty $l }
}

proc rp_dont_use {} {
  global dont_use
  if {[llength $dont_use]} { set_dont_use $dont_use }
}

proc rp_mark {tag} { puts "@@RP $tag" }
proc rp_end {} { puts "@@RP_END" }

proc rp_value {key val} { puts "@@RV $key $val" }

proc rp_timing {tag} {
  rp_mark "$tag wns";          report_wns -digits 3;          rp_end
  rp_mark "$tag tns";          report_tns -digits 3;          rp_end
  rp_mark "$tag worst_slack";  report_worst_slack -max -digits 3; rp_end
  rp_mark "$tag fmax";         report_clock_min_period;       rp_end
}

proc rp_paths_json {path n} {
  report_checks -path_delay max -group_path_count $n -endpoint_path_count 1 \
    -digits 4 -format json > $path
}

proc rp_zero_wire_rc {} {
  # same placement, wire R and C set to (practically) zero: isolates the wire contribution.
  # Exactly 0 makes estimate_parasitics keep the previous parasitics, hence 1e-9.
  set eps 1e-9
  set_wire_rc -signal -resistance $eps -capacitance $eps
  set_wire_rc -clock  -resistance $eps -capacitance $eps
  foreach layer [[ord::get_db_tech] getLayers] {
    if {[$layer getRoutingLevel] > 0} {
      set_layer_rc -layer [$layer getName] -resistance $eps -capacitance $eps
    }
  }
}

proc rp_floorplan_info {} {
  set block [ord::get_db_block]
  set die [$block getDieArea]
  set core [$block getCoreArea]
  set dbu [$block getDefUnits]
  rp_value dbu $dbu
  set d [expr {double($dbu)}]
  rp_value die_um "[expr {[$die xMin]/$d}] [expr {[$die yMin]/$d}] [expr {[$die xMax]/$d}] [expr {[$die yMax]/$d}]"
  rp_value core_um "[expr {[$core xMin]/$d}] [expr {[$core yMin]/$d}] [expr {[$core xMax]/$d}] [expr {[$core yMax]/$d}]"
}
