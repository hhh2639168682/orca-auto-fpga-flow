# Non-project Vivado implementation (opt/place/route) wrapper for prio_encoder64
set out_dir   $::env(FPGA_FLOW_OUTPUT)
set rpt_path  $::env(FPGA_FLOW_TIMING_REPORT)
set synth_rpt $::env(FPGA_FLOW_SYNTH_REPORT)
set synth_dir [file dirname $synth_rpt]

open_checkpoint [file join $synth_dir post_synth.dcp]
opt_design
place_design
phys_opt_design
route_design
write_checkpoint -force [file join $out_dir post_route.dcp]
report_timing_summary -check_timing_verbose -max_paths 10 -file $rpt_path
