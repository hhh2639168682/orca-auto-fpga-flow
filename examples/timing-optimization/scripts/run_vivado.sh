#!/usr/bin/env bash
# Reference Vivado build wrapper compatible with fpga-flow `commands.synth` / `commands.route`.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
STAGE="${FPGA_FLOW_STAGE:?FPGA_FLOW_STAGE is required}"

case "$STAGE" in
  synth) TCL="${SCRIPT_DIR}/vivado_synth.tcl" ;;
  route) TCL="${SCRIPT_DIR}/vivado_route.tcl" ;;
  *)
    echo "Unsupported FPGA_FLOW_STAGE: ${STAGE}" >&2
    exit 2
    ;;
esac

cd "${FPGA_FLOW_OUTPUT:?FPGA_FLOW_OUTPUT is required}"
exec vivado -mode batch -nojournal -nolog -source "$TCL"
