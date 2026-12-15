"""Run operator-configured build scripts under a shared host lock."""

from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import subprocess

from . import evidence, policy


@contextmanager
def build_lock(path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def run(gate, lock_path):
    config = gate.config
    with build_lock(lock_path):
        state = gate.status()
        stage = state["phase"]
        if stage not in policy.build_stages(config) or state["claim"]:
            raise ValueError("a new build stage must be ready")
        if state.get("approved_commands") != config.get("commands", {}):
            raise ValueError("build commands differ from approval or approval snapshot is missing")
        args = config["commands"][stage]
        if (not isinstance(args, list) or not args
                or any(not isinstance(arg, str) or not arg for arg in args)):
            raise ValueError(f"{stage} must be configured as an argument vector")
        evidence.checkout(config["candidate_worktree"], state["candidate"])
        action = gate.next_action()
        if action.get("replayed") or action.get("stage") != stage:
            raise ValueError("build action changed before launch")
        job_id = action["action_id"]
        root = Path(config["artifacts"]) / "build" / job_id
        root.mkdir(parents=True, exist_ok=False)
        report = root / "timing_summary.rpt"
        util_report = root / "utilization.rpt"
        env = dict(
            os.environ, FPGA_FLOW_STAGE=stage, FPGA_FLOW_ACTION_ID=action["action_id"],
            FPGA_FLOW_JOB_ID=job_id, FPGA_FLOW_WORKTREE=config["candidate_worktree"],
            FPGA_FLOW_CANDIDATE=action["candidate"], FPGA_FLOW_BASELINE=action["baseline"],
            FPGA_FLOW_OUTPUT=str(root), FPGA_FLOW_TIMING_REPORT=str(report),
            FPGA_FLOW_UTILIZATION_REPORT=str(util_report),
            FPGA_FLOW_SYNTH_REPORT=state["deliveries"].get("synth", {}).get("path", ""),
        )
        gate.register_build(action["action_id"], job_id)
        with (root / "build.log").open("wb") as log:
            try:
                result = subprocess.run(args, env=env, cwd=config["candidate_worktree"],
                                        stdout=log, stderr=subprocess.STDOUT, check=False)
                code = result.returncode
            except OSError as error:
                log.write(str(error).encode())
                code = 127
        receipt = dict(
            event_id=f"build:{job_id}", stage=stage, action_id=action["action_id"],
            job_id=job_id, candidate=action["candidate"], flow_id=config["flow_id"], exit_code=code,
        )
        if code == 0:
            acceptance = policy.normalize_acceptance(config)
            util_only = (acceptance["kind"] == "utilization" and not acceptance["check_timing"]
                         and stage == policy.final_build_stage(config))
            try:
                primary = util_report if (util_only and not report.exists()) else report
                primary_file = evidence.local_file(root, primary.name)
                receipt.update(report=str(primary_file.relative_to(config["artifacts"])),
                               report_sha256=evidence.digest(primary_file))
                if util_report.exists() and primary_file != util_report.resolve():
                    util_file = evidence.local_file(root, util_report.name)
                    receipt.update(
                        utilization_report=str(util_file.relative_to(config["artifacts"])),
                        utilization_report_sha256=evidence.digest(util_file),
                    )
            except (OSError, ValueError) as error:
                receipt.update(exit_code=1, reason=str(error))
        output = root / "receipt.json"
        temporary = root / "receipt.tmp"
        temporary.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
        temporary.replace(output)
        return gate.record_report(receipt)
