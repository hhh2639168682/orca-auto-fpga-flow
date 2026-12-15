# FPGA Agent Flow

FPGA Agent Flow coordinates multi-agent FPGA engineering workflows with Orca Bot — covering feature development, bug fixes, timing closure and resource optimization. Independent workers plan, review, implement and verify changes. A Python Gate uses Git commits, simulation evidence and Vivado reports to decide whether a candidate can advance.

[简体中文](README.zh-CN.md)

## Run the 64-bit priority encoder demo

From the repository root on Linux or WSL, use Python 3.10+, Git and Icarus Verilog (`sudo apt-get install iverilog` on Ubuntu).

```sh
python3 examples/timing-optimization/run_demo.py
```

Watch the Gate reject a relaxed clock constraint and check a same-cycle 8×8 encoder against the linear baseline. Review and approval are scripted. Icarus runs 76 cases per design. **Default timing reports are synthetic.** Use `--vivado` to measure timing or `--mock` to replay the workflow without an HDL simulator. [Explore the example and inspect its logs](examples/timing-optimization/README.md)

## Architecture

![FPGA Agent Flow architecture showing the engineer, Orca Bot, worker roles, engineering Gate and project tools](docs/figures/architecture.svg)

The Bot coordinates workers and routes approvals to the engineer. The Gate uses Git commits, simulation evidence and Vivado reports to decide what advances.

<details>
<summary>Bot interaction, timing workflow and scheduled operation</summary>

![Bot configuration, worker dispatch and Gate interaction](docs/figures/bot-gate-interaction.svg)

![Timing workflow from planning to a decision based on routed evidence](docs/figures/timing-workflow.svg)

![Scheduled dispatch, build handoff and hourly reporting](docs/figures/automation-flow.svg)

</details>

## Try the Gate offline

From the repository root with Python 3.10+ and Git, run

```sh
PYTHONPATH=src python3 examples/offline_demo.py
```

The demo uses real temporary Git worktrees and SQLite with simulated worker, simulation and build receipts. No Orca or Vivado installation is needed. It shows why a better setup WNS can still fail a hold check. `accepted` allows negative slack. `closed` covers only the configured checks and requires separate project sign-off.

## Quick start

1. Install Python 3.10+, Git and Orca on Linux. Set up at least one supported Orca agent.
2. Install the CLI with `python3 -m pip install .`. Run `fpga-flow --help`.
3. Copy a project config template: [timing optimization](configs/project.example.json), [feature development](configs/feature-dev.example.json), [simulation-only bugfix](configs/bugfix-sim.example.json), or [area optimization](configs/area-optimization.example.json). Set your worktrees, workflow policy and build commands.
4. Initialize the Gate with `fpga-flow --config /path/to/project.json init --baseline FULL_COMMIT` (adding `--report baseline.rpt` and optionally `--utilization-report util.rpt` when your acceptance policy compares against a baseline build).
5. Configure the Bot using [the Orca guide](docs/orca-setup.md). Connect simulation and Vivado using [the integration contract](docs/project-integration.md).

A single model can run each role in a separate worker. Set a different model for review in the project config to enable cross-model review. Approve builds from an operator session.

## Design and verification

- [Architecture](docs/architecture.md) covers the Gate, worker receipts and recovery.
- [General FPGA workflows](docs/workflows.md) covers `sim`, `synth` signoff, `route` timing closure, utilization optimization and per-role `allowed_paths`.
- [Orchestration roles](docs/multi-agent.md), [scheduled operation](docs/automation.md) and [project knowledge](docs/knowledge-integration.md).
- [Priority encoder example](examples/timing-optimization/README.md) includes RTL, a testbench and Vivado scripts.
- [Practice report](docs/case-study.md) describes how a team ran experiments in parallel while serializing Vivado jobs.
- Run `PYTHONPATH=src python3 -m unittest discover -s tests -v` for the portable control-layer tests. The Icarus tests run when iverilog and vvp are available. Project acceptance uses your own simulator and Vivado reports.

Apache-2.0. See [LICENSE](LICENSE).
