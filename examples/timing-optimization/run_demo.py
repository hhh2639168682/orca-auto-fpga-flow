#!/usr/bin/env python3
"""Exercise the real Gate with scripted worker decisions on a priority encoder.

Default: Icarus RTL simulation and synthetic timing. Use --mock to replay a
fixed example without simulation or --vivado for measured timing.
"""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

EXAMPLE_DIR = Path(__file__).resolve().parent
REPO_ROOT = EXAMPLE_DIR.parents[1]
SRC_DIR = REPO_ROOT / "src"


def cli_env() -> dict:
    env = dict(os.environ)
    existing = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = f"{SRC_DIR}{os.pathsep}{existing}" if existing else str(SRC_DIR)
    return env


def run_cli(config: Path, *args: str, expect_ok: bool = True) -> dict:
    cmd = [sys.executable, "-m", "fpga_agent_flow.cli", "--config", str(config), *args]
    proc = subprocess.run(cmd, env=cli_env(), capture_output=True, text=True, check=False)
    stream = proc.stdout if proc.returncode == 0 else proc.stderr
    try:
        payload = json.loads(stream)
    except json.JSONDecodeError as error:
        raise RuntimeError(f"Unexpected CLI response: {stream}") from error
    if expect_ok and (proc.returncode != 0 or not payload.get("ok")):
        raise RuntimeError(f"CLI failed ({' '.join(args)}): {stream}")
    if not expect_ok and proc.returncode == 0:
        raise RuntimeError(f"Expected CLI failure for ({' '.join(args)}), but succeeded")
    return payload


def git(cwd: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(cwd), *args], capture_output=True, text=True, check=False
    )
    if proc.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {proc.stderr.strip()}")
    return proc.stdout.strip()


def write_json(path: Path, data: dict) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return path


def register_and_prepare_worker(config: Path, artifacts: Path, stage: str) -> tuple[str, dict]:
    action = run_cli(config, "next-action")["result"]
    if action["stage"] != stage:
        raise RuntimeError(f"Expected stage {stage}, got {action['stage']}")
    action_id = action["action_id"]
    identity = {
        "task_id": f"demo-task-{action_id[:8]}",
        "dispatch_id": f"demo-dispatch-{action_id[:8]}",
        "run_id": f"demo-run-{action_id[:8]}",
    }
    run_cli(
        config, "register-dispatch",
        "--action-id", action_id,
        "--task-id", identity["task_id"],
        "--dispatch-id", identity["dispatch_id"],
        "--run-id", identity["run_id"],
    )
    (artifacts / "worker" / action_id).mkdir(parents=True, exist_ok=True)
    return action_id, identity


def submit_worker(
    config: Path,
    artifacts: Path,
    *,
    action_id: str,
    stage: str,
    identity: dict,
    artifact: str,
    candidate: str | None = None,
    verdict: str | None = None,
    event_suffix: str = "",
    expect_ok: bool = True,
) -> dict:
    receipt_path = write_json(
        artifacts / "worker" / action_id / f"receipt{event_suffix}.json",
        {
            "event_id": f"worker:{action_id}{event_suffix}",
            "action_id": action_id,
            "stage": stage,
            "outcome": "done",
            **identity,
            "candidate": candidate,
            "artifact": artifact,
            "verdict": verdict,
        },
    )
    return run_cli(config, "record-worker", str(receipt_path), expect_ok=expect_ok)


def run_demo(workdir: Path, *, use_vivado=False, mock=False, quiet=False) -> dict:
    if mock and use_vivado:
        raise ValueError("Choose only one of --mock and --vivado")
    if not mock:
        required = ["iverilog", "vvp"] + (["bash", "vivado"] if use_vivado else [])
        missing = [name for name in required if not shutil.which(name)]
        if missing:
            raise RuntimeError("Missing " + ", ".join(missing) +
                               ". Install the required tools or use --mock for a scripted replay.")
    mode = "mock" if mock else ("vivado" if use_vivado else "iverilog")
    flow_id = f"prio-encoder64-demo-{mode}"
    timing_source = "Vivado" if use_vivado else "SYNTHETIC"
    workdir = workdir.resolve()

    def log(msg: str) -> None:
        if not quiet:
            print(msg)

    baseline_dir = workdir / "baseline"
    candidate_dir = workdir / "candidate"
    artifacts_dir = workdir / "artifacts"
    lock_file = workdir / "shared-vivado.lock"
    config_path = workdir / "project.json"

    shutil.copytree(EXAMPLE_DIR / "project", baseline_dir)
    artifacts_dir.mkdir(parents=True, exist_ok=True)

    # 1. Initialize a clean Git repository + separate candidate worktree
    git(baseline_dir, "init", "-q")
    git(baseline_dir, "config", "user.name", "FPGA Demo")
    git(baseline_dir, "config", "user.email", "demo@example.invalid")
    git(baseline_dir, "config", "commit.gpgsign", "false")
    git(baseline_dir, "config", "core.hooksPath", str(workdir / "no-hooks"))
    git(baseline_dir, "add", ".")
    git(baseline_dir, "commit", "-qm", "baseline: linear 64-bit priority encoder")
    baseline_commit = git(baseline_dir, "rev-parse", "HEAD")
    git(baseline_dir, "worktree", "add", "-qd", str(candidate_dir), baseline_commit)

    # 2. Generate routed baseline timing report
    build_cmd = (
        ["bash", str(EXAMPLE_DIR / "scripts" / "run_vivado.sh")]
        if use_vivado
        else [sys.executable, str(EXAMPLE_DIR / "scripts" / "demo_build.py")]
    )
    baseline_report = artifacts_dir / "baseline_routed.rpt"
    if use_vivado:
        synth_out = artifacts_dir / "baseline_synth"
        synth_out.mkdir(parents=True, exist_ok=True)
        synth_rpt = synth_out / "timing_summary.rpt"
        route_out = artifacts_dir / "baseline_route"
        route_out.mkdir(parents=True, exist_ok=True)
        for stg, out_dir, rpt in (("synth", synth_out, synth_rpt), ("route", route_out, baseline_report)):
            env = dict(
                os.environ,
                FPGA_FLOW_STAGE=stg,
                FPGA_FLOW_WORKTREE=str(baseline_dir),
                FPGA_FLOW_CANDIDATE=baseline_commit,
                FPGA_FLOW_JOB_ID=f"baseline-{stg}",
                FPGA_FLOW_OUTPUT=str(out_dir),
                FPGA_FLOW_TIMING_REPORT=str(rpt),
                FPGA_FLOW_SYNTH_REPORT=str(synth_rpt),
            )
            subprocess.run(build_cmd, env=env, cwd=baseline_dir, check=True)
    else:
        env = dict(
            os.environ,
            FPGA_FLOW_STAGE="route",
            FPGA_FLOW_WORKTREE=str(baseline_dir),
            FPGA_FLOW_CANDIDATE=baseline_commit,
            FPGA_FLOW_JOB_ID="baseline-route",
            FPGA_FLOW_OUTPUT=str(artifacts_dir),
            FPGA_FLOW_TIMING_REPORT=str(baseline_report),
        )
        subprocess.run(build_cmd, env=env, cwd=baseline_dir, check=True, capture_output=True)

    # 3. Write project.json and initialize the Gate
    write_json(
        config_path,
        {
            "flow_id": flow_id,
            "goal": "Close 300 MHz user_clk setup timing on prio_encoder64 without changing cycle latency.",
            "workspace": "baseline",
            "candidate_worktree": "candidate",
            "artifacts": "artifacts",
            "database": "gate.sqlite3",
            "claim_seconds": 3600,
            "allowed_paths": ["rtl/prio_encoder64.v"],
            "methods": ["group combinational logic (8x8 tree)", "reduce fanout"],
            "simulation_pass_marker": "MOCK_FIXTURE_OK" if mock else "FPGA_FLOW_PASS",
            "timing": {
                "target_clock": "user_clk",
                "min_gain_ns": "0.100",
                "max_attempts": 3,
                "max_unconstrained": 0,
            },
            "agents": {
                role: {"agent": "codex"}
                for role in ("plan", "review", "impl", "tb", "verify")
            },
            "commands": {
                "synth": build_cmd,
                "route": build_cmd,
            },
        },
    )

    init_state = run_cli(
        config_path, "init", "--baseline", baseline_commit, "--report", "baseline_routed.rpt"
    )["result"]
    base_wns = init_state["baseline_metrics"]["wns"]
    base_fail = init_state["baseline_metrics"]["failures"]

    log("=== FPGA Agent Flow | 64-bit encoder | scripted review and approval ===")
    log(f"Workspace : {workdir}")
    log(f"Timing    : {timing_source}" + ("" if use_vivado else " (fixed fixtures, no timing analysis)"))
    log("RTL       : " + ("MOCK ONLY (no simulation)" if mock else "Icarus Verilog, both revisions"))
    log(f"[1/8] INIT       baseline={baseline_commit[:8]}  user_clk WNS={base_wns} ns  failing_endpoints={base_fail}")

    # 4. Plan #1 (violates same-cycle contract) -> Review REJECT -> Revise
    a_plan1, id_plan1 = register_and_prepare_worker(config_path, artifacts_dir, "plan")
    (artifacts_dir / "plan_v1.md").write_text(
        "# Plan v1\nAdd an extra pipeline register stage in prio_encoder64 to split combinational depth.\n",
        encoding="utf-8",
    )
    submit_worker(config_path, artifacts_dir, action_id=a_plan1, stage="plan", identity=id_plan1, artifact="plan_v1.md")

    a_rev1, id_rev1 = register_and_prepare_worker(config_path, artifacts_dir, "review")
    (artifacts_dir / "review_v1.md").write_text(
        "# Review v1 (REJECT)\nAdding a pipeline register changes latency from 1 cycle to 2 cycles, violating the same-cycle contract.\n",
        encoding="utf-8",
    )
    rev1_res = submit_worker(
        config_path, artifacts_dir, action_id=a_rev1, stage="review",
        identity=id_rev1, artifact="review_v1.md", verdict="reject",
    )["result"]
    log(f"[2/8] REVIEW #1  verdict=reject -> phase={rev1_res['phase']} (caught latency-breaking proposal)")

    run_cli(config_path, "revise-review", "--event-id", "demo:revise-review-1")

    # 5. Plan #2 (8x8 same-cycle grouped tree) -> Review APPROVE -> Candidate prepared
    a_plan2, id_plan2 = register_and_prepare_worker(config_path, artifacts_dir, "plan")
    (artifacts_dir / "plan_v2.md").write_text(
        "# Plan v2\nRefactor 64-bit linear priority chain into a same-cycle 8x8 two-level grouped tree in rtl/prio_encoder64.v.\n",
        encoding="utf-8",
    )
    submit_worker(config_path, artifacts_dir, action_id=a_plan2, stage="plan", identity=id_plan2, artifact="plan_v2.md")

    a_rev2, id_rev2 = register_and_prepare_worker(config_path, artifacts_dir, "review")
    (artifacts_dir / "review_v2.md").write_text(
        "# Review v2 (APPROVE)\nSame-cycle semantics preserved across reset, idle, empty req, and tie-breaking.\n",
        encoding="utf-8",
    )
    rev2_res = submit_worker(
        config_path, artifacts_dir, action_id=a_rev2, stage="review",
        identity=id_rev2, artifact="review_v2.md", verdict="approve",
    )["result"]
    log(f"[3/8] REVIEW #2  verdict=approve -> phase={rev2_res['phase']} (8x8 grouped tree approved)")

    cand_action = run_cli(config_path, "next-action")["result"]["action_id"]
    run_cli(config_path, "candidate-created", "--event-id", "demo:candidate-1", "--action-id", cand_action)

    # 6. Exercise the path restriction using a deliberately relaxed constraint.
    a_impl, id_impl = register_and_prepare_worker(config_path, artifacts_dir, "impl")
    (artifacts_dir / "impl_notes.md").write_text("Implementation notes.\n", encoding="utf-8")
    xdc_file = candidate_dir / "constraints" / "user_clk.xdc"
    xdc_file.write_text("create_clock -name user_clk -period 10.000 [get_ports clk]\n", encoding="utf-8")
    git(candidate_dir, "commit", "-qam", "cheat: relax clock constraint to 100MHz")
    cheat_commit = git(candidate_dir, "rev-parse", "HEAD")

    cheat_resp = submit_worker(
        config_path, artifacts_dir, action_id=a_impl, stage="impl", identity=id_impl,
        artifact="impl_notes.md", candidate=cheat_commit, event_suffix="-cheat", expect_ok=False,
    )
    if "outside allowed_paths" not in cheat_resp["error"]:
        raise RuntimeError(cheat_resp["error"])
    log(f"[4/8] GUARDRAIL  Blocked XDC cheat commit {cheat_commit[:8]}: {cheat_resp['error']}")

    # Reset cheat commit and apply real RTL optimization inside allowed_paths (`rtl/`)
    git(candidate_dir, "checkout", "--detach", "-q", baseline_commit)
    shutil.copyfile(
        EXAMPLE_DIR / "candidates" / "prio_encoder64_grouped.v",
        candidate_dir / "rtl" / "prio_encoder64.v",
    )
    git(candidate_dir, "commit", "-qam", "opt: same-cycle 8x8 grouped priority encoder")
    candidate_commit = git(candidate_dir, "rev-parse", "HEAD")

    impl_res = submit_worker(
        config_path, artifacts_dir, action_id=a_impl, stage="impl", identity=id_impl,
        artifact="impl_notes.md", candidate=candidate_commit,
    )["result"]
    log(f"[5/8] IMPL       Accepted RTL-only commit {candidate_commit[:8]} -> phase={impl_res['phase']}")

    # 7. Testbench prep & independent verification
    a_tb, id_tb = register_and_prepare_worker(config_path, artifacts_dir, "tb")
    (artifacts_dir / "tb_plan.md").write_text(
        "# Test Plan\n76 cases: reset, idle, empty req, 64 single-hot bits, cross-group tie-breaking, back-to-back.\n",
        encoding="utf-8",
    )
    submit_worker(
        config_path, artifacts_dir, action_id=a_tb, stage="tb", identity=id_tb,
        artifact="tb_plan.md", candidate=candidate_commit,
    )

    a_ver, id_ver = register_and_prepare_worker(config_path, artifacts_dir, "verify")
    sim_proc = subprocess.run(
        [
            sys.executable, str(EXAMPLE_DIR / "scripts" / "verify_sim.py"),
            "--worktree", str(candidate_dir), "--baseline-dir", str(baseline_dir),
            "--artifacts", str(artifacts_dir),
            "--action-id", a_ver,
            "--baseline", baseline_commit,
            "--candidate", candidate_commit,
            "--flow-id", flow_id,
            *(["--mock"] if mock else []),
        ],
        capture_output=True, text=True, check=False,
    )
    if sim_proc.returncode != 0:
        raise RuntimeError(f"Verification failed: {sim_proc.stdout}\n{sim_proc.stderr}")

    ver_record = json.loads((artifacts_dir / "verification" / "verify.json").read_text(encoding="utf-8"))
    ver_res = submit_worker(
        config_path, artifacts_dir, action_id=a_ver, stage="verify", identity=id_ver,
        artifact="verification/verify.json", candidate=candidate_commit,
    )["result"]
    if ver_record["mock"] != mock:
        raise RuntimeError("Verification mode mismatch")
    proof = "MOCK fixture matched, RTL not run" if mock else "Icarus: baseline 76/76, candidate 76/76"
    log(f"[6/8] VERIFY     {proof} -> phase={ver_res['phase']}")

    # 8. Operator build approval + serialized synth & route builds
    app_action = run_cli(config_path, "next-action")["result"]["action_id"]
    run_cli(
        config_path, "apply-decision", "approve",
        "--event-id", "demo:approve-1", "--action-id", app_action,
    )

    synth_res = run_cli(config_path, "run-build", "--lock", str(lock_file))["result"]
    if synth_res["phase"] != "route":
        raise RuntimeError(f"Synthesis failed: {synth_res}. See {artifacts_dir / 'build'}")
    mid_report = run_cli(config_path, "hourly-report")["result"]["projects"][0]
    log(
        f"[7/8] BUILD      synth done -> phase={synth_res['phase']} "
        f"(baseline still {mid_report['accepted_baseline_wns_ns']} ns; synth never promotes baseline)"
    )

    route_res = run_cli(config_path, "run-build", "--lock", str(lock_file))["result"]
    if route_res["phase"] not in {"accepted", "closed", "miss", "exhausted"}:
        raise RuntimeError(f"Implementation failed: {route_res}. See {artifacts_dir / 'build'}")
    final_report = run_cli(config_path, "hourly-report")["result"]["projects"][0]
    final_wns = final_report["current_candidate_wns_ns"]
    promoted = route_res["phase"] in {"accepted", "closed"}
    expected = candidate_commit if promoted else baseline_commit
    if run_cli(config_path, "status")["result"]["baseline"] != expected:
        raise RuntimeError("Unexpected accepted baseline")
    log(f"                 route -> {route_res['phase']} ({route_res['reason']})")
    log(f"                 {timing_source} global WNS: {base_wns} ns -> {final_wns} ns")
    log(f"                 accepted baseline: {expected[:8]} (promoted={promoted})")

    # 9. Guardrail Demo #2: Idempotent replay vs tampered event_id rejection
    route_receipt_path = next(
        p for p in (artifacts_dir / "build").glob("*/receipt.json")
        if json.loads(p.read_text(encoding="utf-8")).get("stage") == "route"
    )
    replayed = run_cli(config_path, "record-report", str(route_receipt_path))["result"]
    if not replayed.get("replayed"):
        raise RuntimeError("Expected idempotent replay on identical route receipt")

    tampered = json.loads(route_receipt_path.read_text(encoding="utf-8"))
    tampered["exit_code"] = 1
    tampered_path = write_json(artifacts_dir / "tampered_receipt.json", tampered)
    tamper_resp = run_cli(config_path, "record-report", str(tampered_path), expect_ok=False)
    if "event_id already used" not in tamper_resp["error"]:
        raise RuntimeError(tamper_resp["error"])
    log(
        f"[8/8] AUDIT      Replay idempotent={replayed['replayed']} | "
        f"Tampered event rejected: {tamper_resp['error']}"
    )

    log("")
    log("Hourly report snapshot:")
    log(json.dumps(final_report, indent=2, ensure_ascii=False))
    return {
        "mode": mode, "timing_source": timing_source, "promoted": promoted,
        "verification": ver_record,
        "baseline_commit": baseline_commit,
        "candidate_commit": candidate_commit,
        "baseline_wns": base_wns,
        "final_wns": final_wns,
        "final_phase": route_res["phase"],
        "hourly_report": final_report,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--workdir", type=Path, default=None,
        help="Persist generated git repo, SQLite DB, and artifacts in this directory.",
    )
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--mock", action="store_true",
                       help="Replay fixture data without RTL simulation or timing analysis.")
    modes.add_argument(
        "--vivado", action="store_true",
        help="Run Icarus and Vivado for both designs.",
    )
    parser.add_argument("--quiet", action="store_true", help="Suppress step-by-step logs.")
    args = parser.parse_args()

    if args.workdir is not None:
        workdir = args.workdir.resolve()
        if workdir.exists():
            raise SystemExit(f"Error: --workdir already exists: {workdir}")
        workdir.mkdir(parents=True)
        run_demo(workdir, use_vivado=args.vivado, mock=args.mock, quiet=args.quiet)
        if not args.quiet:
            print(f"\nInspect state anytime with:\n  PYTHONPATH={SRC_DIR} python3 -m fpga_agent_flow.cli --config {workdir / 'project.json'} status")
    else:
        with tempfile.TemporaryDirectory(prefix="fpga-flow-demo-") as tmp:
            run_demo(Path(tmp), use_vivado=args.vivado, mock=args.mock, quiet=args.quiet)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (RuntimeError, OSError, subprocess.CalledProcessError) as error:
        sys.exit(f"Demo error: {error}")
