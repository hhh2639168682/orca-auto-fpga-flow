# Non-project Vivado synthesis wrapper for prio_encoder64
set worktree $::env(FPGA_FLOW_WORKTREE)
set out_dir  $::env(FPGA_FLOW_OUTPUT)
set rpt_path $::env(FPGA_FLOW_TIMING_REPORT)
set part     [expr {[info exists ::env(FPGA_FLOW_PART)] ? $::env(FPGA_FLOW_PART) : "xc7a100tcsg324-1"}]

read_verilog [file join $worktree rtl prio_encoder64.v]
read_verilog [file join $worktree rtl timing_top.v]
read_xdc     [file join $worktree constraints user_clk.xdc]

synth_design -top timing_top -part $part
write_checkpoint -force [file join $out_dir post_synth.dcp]
report_timing_summary -check_timing_verbose -max_paths 10 -file $rpt_path
