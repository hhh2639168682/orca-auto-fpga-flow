# Changelog

## Unreleased

- Generalize FPGA workflows beyond timing closure: support `sim`, `synth`, and `route` pipelines.
- Add pluggable `acceptance` policies (`timing`, `verification`, `signoff`, `utilization`) with Vivado `report_utilization` parsing (7-Series and UltraScale) and optional `FPGA_FLOW_UTILIZATION_REPORT` collection.
- Support per-role `allowed_paths` (`{"impl": [...], "tb": [...]}`) so testbench workers can commit isolated tests while keeping `impl` and `tb` mutually isolated.
- Add example configurations for bugfix (`sim`), feature development (`synth` signoff), and area optimization (`utilization`), plus workflow documentation and regression tests.

## 0.1.0rc2

- Add a runnable 64-bit priority encoder example with scripted worker decisions and real Gate checks.
- Simulate both RTL revisions with Icarus by default. Require explicit --mock for fixture-only replay.
- Include a shared timing harness and optional Vivado batch flow. Label synthetic timing in the demo.
- Exercise the example and a deliberately broken RTL candidate in Linux CI.

## 0.1.0rc1

- Offline demonstration with three synthetic decisions and temporary worktrees.
- Validate target endpoints at initialization and compare decimal thresholds consistently.
- Capture command arguments for operator approval and flag rejected reviews for follow-up.

- SQLite action claims, workflow transitions and idempotent result registration.
- Orca Bot worker dispatch, completion import and hourly summaries.
- User-supplied Vivado and simulation integration with routed timing acceptance.
- English and Chinese entry points, configuration template and anonymized practice report.
