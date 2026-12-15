"""Write deterministic test fixtures for the timing parser. No timing analysis."""

import os
from pathlib import Path


def main():
    stage = os.environ["FPGA_FLOW_STAGE"]
    job = os.environ["FPGA_FLOW_JOB_ID"]
    if stage == "synth":
        state, wns, tns, failures = "Synthesized", "0.410", "0.000", 0
    elif stage == "route" and job == "baseline-route":
        state, wns, tns, failures = "Routed", "-0.820", "-4.920", 6
    elif stage == "route":
        state, wns, tns, failures = "Routed", "0.285", "0.000", 0
    else:
        raise ValueError(stage)
    row = f"{wns} {tns} {failures} 7 0.115 0.000 0 7 1.120 0.000 0 7"
    report = Path(os.environ["FPGA_FLOW_TIMING_REPORT"])
    report.write_text(f"""SYNTHETIC TIMING FIXTURE | No Vivado measurement
| Job ID : {job}
| Commit : {os.environ['FPGA_FLOW_CANDIDATE']}
| Design State : {state}
4. checking unconstrained_internal_endpoints (0)
| Design Timing Summary
 WNS(ns) TNS(ns) Failing Total WHS(ns) THS(ns) Failing Total WPWS(ns) TPWS(ns) Failing Total
 ------- ------- ------- ----- ------- ------- ------- ----- -------- -------- ------- -----
 {row}
| Intra Clock Table
 user_clk {row}
| Inter Clock Table
""", encoding="utf-8")


if __name__ == "__main__":
    main()
