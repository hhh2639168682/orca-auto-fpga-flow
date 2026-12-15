"""Tests for generalized FPGA development workflows: sim, synth signoff, and utilization."""

from contextlib import closing
import json
from pathlib import Path
import sys
import tempfile
import unittest

from fpga_agent_flow import evidence, jobs, orca, policy
from fpga_agent_flow.cli import summary
from fpga_agent_flow.gate import Gate, configuration


def timing_report(stage, wns, tns="0.000", failures=0, whs="0.100"):
    return f"""| Design State : {stage}
4. checking unconstrained_internal_endpoints (0)
| Design Timing Summary
    WNS(ns) TNS(ns)
    ------- -------
    {wns} {tns} {failures} 12 {whs} 0 0 12 0.2 0 0 12
| Intra Clock Table
    user_clk {wns} {tns} {failures} 12 {whs} 0 0 12
| Inter Clock Table
"""


def util_report(luts, ffs=400, bram=2, dsp=0, *, ultrascale=False):
    prefix = "CLB" if ultrascale else "Slice"
    return f"""+-------------------------+------+-------+------------+-----------+-------+
|        Site Type        | Used | Fixed | Prohibited | Available | Util% |
+-------------------------+------+-------+------------+-----------+-------+
| {prefix} LUTs*              | {luts} |     0 |          0 |     63400 |  1.58 |
| {prefix} Registers          | {ffs} |     0 |          0 |    126800 |  0.32 |
| Block RAM Tile          | {bram} |     0 |          0 |       135 |  1.48 |
| DSPs                    | {dsp} |     0 |          0 |       240 |  0.00 |
+-------------------------+------+-------+------------+-----------+-------+
"""


class WorkflowScenarioTests(unittest.TestCase):
    def make_repo(self, cfg_overrides):
        sandbox = tempfile.TemporaryDirectory()
        self.addCleanup(sandbox.cleanup)
        root = Path(sandbox.name)
        work = root / "baseline"
        cand = root / "candidate"
        artifacts = root / "artifacts"
        work.mkdir()
        artifacts.mkdir()
        (work / "rtl").mkdir()
        (work / "tb").mkdir()
        (work / "rtl/core.v").write_text("module core; endmodule\n", encoding="utf-8")
        (work / "tb/tb_core.v").write_text("module tb_core; endmodule\n", encoding="utf-8")
        evidence.git(work, "init", "-q")
        evidence.git(work, "config", "user.name", "Tester")
        evidence.git(work, "config", "user.email", "tester@example.invalid")
        evidence.git(work, "add", ".")
        evidence.git(work, "commit", "-qm", "baseline")
        baseline = evidence.git(work, "rev-parse", "HEAD")
        evidence.git(work, "worktree", "add", "-qd", str(cand), baseline)

        cfg = {
            "flow_id": "scenario-test",
            "goal": "General FPGA engineering task.",
            "workspace": "baseline",
            "candidate_worktree": "candidate",
            "artifacts": "artifacts",
            "database": "gate.sqlite3",
            "allowed_paths": {"impl": ["rtl/"], "tb": ["tb/"]},
            "simulation_pass_marker": "FPGA_FLOW_PASS",
            "agents": {role: {"agent": "codex"} for role in ("plan", "review", "impl", "tb", "verify")},
        }
        cfg.update(cfg_overrides)
        cfg_path = root / "project.json"
        cfg_path.write_text(json.dumps(cfg), encoding="utf-8")
        config = configuration(cfg_path)
        gate = Gate(config)
        self.addCleanup(gate.db.close)
        (artifacts / "note.txt").write_text("evidence\n", encoding="utf-8")
        return root, work, cand, artifacts, baseline, config, gate

    def put(self, artifacts, relative, content):
        path = artifacts / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content if isinstance(content, str) else json.dumps(content), encoding="utf-8")
        return path

    def dispatch_worker(self, gate, stage, *, candidate=None, artifact="note.txt", verdict=None):
        action = gate.next_action()
        self.assertEqual(action["stage"], stage)
        aid = action["action_id"]
        ids = dict(task_id=f"t-{aid}", dispatch_id=f"d-{aid}", run_id=f"r-{aid}")
        gate.register_dispatch(aid, ids)
        return dict(
            event_id=f"ev-{aid}", action_id=aid, stage=stage, outcome="done",
            **ids, candidate=candidate, artifact=artifact, verdict=verdict,
        )

    def submit_verify(self, gate, config, artifacts, baseline, commit, *, passed=4, planned=4):
        receipt = self.dispatch_worker(gate, "verify", candidate=commit, artifact="verify.json")
        log = self.put(artifacts, f"sim-{receipt['action_id']}.log", "FPGA_FLOW_PASS\n")
        self.put(artifacts, "verify.json", dict(
            action_id=receipt["action_id"], baseline=baseline, candidate=commit,
            flow_id=config["flow_id"], exit_code=0,
            cases=dict(planned=planned, passed=passed, failed=0, skipped=0),
            log=log.name, log_sha256=evidence.digest(log),
        ))
        return gate.record_worker(receipt)

    def test_sim_only_workflow_with_role_isolated_tb_commits_and_next_round(self):
        _, work, cand, artifacts, baseline, config, gate = self.make_repo({
            "workflow": "sim",
            "acceptance": {"kind": "verification", "min_cases": 4, "max_attempts": 2, "close_on_pass": False},
        })
        # No Vivado baseline report required for sim workflow
        gate.init(baseline)
        self.assertIsNone(summary(gate)["accepted_baseline_wns_ns"])
        self.assertEqual(summary(gate)["workflow"], "sim")
        self.assertEqual(summary(gate)["acceptance"], "verification")

        gate.record_worker(self.dispatch_worker(gate, "plan"))
        gate.record_worker(self.dispatch_worker(gate, "review", verdict="approve"))
        gate.candidate_created("cand-1", gate.next_action()["action_id"])

        # impl cannot touch tb/
        (cand / "tb/tb_core.v").write_text("// illegal impl edit\n", encoding="utf-8")
        evidence.git(cand, "commit", "-qam", "impl touches tb")
        bad_impl = evidence.git(cand, "rev-parse", "HEAD")
        with self.assertRaisesRegex(ValueError, "outside allowed_paths"):
            gate.record_worker(self.dispatch_worker(gate, "impl", candidate=bad_impl))
        self.assertEqual(gate.status()["phase"], "impl")

        # impl edits rtl/ validly
        evidence.git(cand, "reset", "--hard", "-q", baseline)
        (cand / "rtl/core.v").write_text("module core; // fixed bug\nendmodule\n", encoding="utf-8")
        evidence.git(cand, "commit", "-qam", "fix rtl bug")
        impl_commit = evidence.git(cand, "rev-parse", "HEAD")
        gate.record_worker(self.dispatch_worker(gate, "impl", candidate=impl_commit))

        # tb cannot touch rtl/
        (cand / "rtl/core.v").write_text("module core; // illegal tb edit\nendmodule\n", encoding="utf-8")
        evidence.git(cand, "commit", "-qam", "tb touches rtl")
        bad_tb = evidence.git(cand, "rev-parse", "HEAD")
        with self.assertRaisesRegex(ValueError, "outside allowed_paths"):
            gate.record_worker(self.dispatch_worker(gate, "tb", candidate=bad_tb))
        self.assertEqual(gate.status()["phase"], "tb")

        # tb adds directed regression test under tb/
        evidence.git(cand, "reset", "--hard", "-q", impl_commit)
        (cand / "tb/tb_core.v").write_text("module tb_core; // regression test\nendmodule\n", encoding="utf-8")
        evidence.git(cand, "commit", "-qam", "add regression test")
        tb_commit = evidence.git(cand, "rev-parse", "HEAD")
        self.assertEqual(gate.record_worker(self.dispatch_worker(gate, "tb", candidate=tb_commit))["phase"], "verify")

        # verify closes round 1 as accepted and promotes baseline to tb_commit
        res = self.submit_verify(gate, config, artifacts, baseline, tb_commit, passed=4, planned=4)
        self.assertEqual(res["phase"], "accepted")
        self.assertEqual(gate.status()["baseline"], tb_commit)

        # Round 2 can start cleanly from the promoted baseline
        evidence.git(work, "checkout", "-q", "--detach", tb_commit)
        self.assertEqual(gate.resume("round-2", "next-round")["phase"], "plan")
        self.assertEqual(gate.status()["round"], 2)

    def test_synth_signoff_feature_workflow_and_resource_ceiling(self):
        root, _, cand, artifacts, baseline, config, gate = self.make_repo({
            "workflow": "synth",
            "acceptance": {
                "kind": "signoff",
                "target_clock": "user_clk",
                "min_wns_ns": "0.000",
                "max_unconstrained": 0,
                "max_luts": 1000,
                "close_on_pass": True,
            },
            "commands": {"synth": [sys.executable, "-c", "pass"]},
        })
        # Feature bring-up needs no baseline timing report when allow_timing_regression=True
        gate.init(baseline)
        gate.record_worker(self.dispatch_worker(gate, "plan"))
        gate.record_worker(self.dispatch_worker(gate, "review", verdict="approve"))
        gate.candidate_created("cand", gate.next_action()["action_id"])
        (cand / "rtl/core.v").write_text("module core; // new feature\nendmodule\n", encoding="utf-8")
        evidence.git(cand, "commit", "-qam", "implement feature")
        commit = evidence.git(cand, "rev-parse", "HEAD")
        gate.record_worker(self.dispatch_worker(gate, "impl", candidate=commit))
        gate.record_worker(self.dispatch_worker(gate, "tb", candidate=commit))
        self.submit_verify(gate, config, artifacts, baseline, commit)
        self.assertEqual(gate.status()["phase"], "approval")
        gate.approval("ok-synth", gate.next_action()["action_id"], True)
        self.assertEqual(gate.status()["phase"], "synth")

        # Run real jobs.run() writing both timing_summary.rpt and utilization.rpt (within max_luts=1000)
        script = (
            "import os; from pathlib import Path; "
            f"Path(os.environ['FPGA_FLOW_TIMING_REPORT']).write_text({timing_report('Synthesized', '0.150')!r}); "
            f"Path(os.environ['FPGA_FLOW_UTILIZATION_REPORT']).write_text({util_report(850, ultrascale=True)!r})"
        )
        config["commands"]["synth"] = [sys.executable, "-c", script]
        # Update approval snapshot so jobs.run() sees the matching approved command
        with gate.transaction():
            state = gate.status()
            state["approved_commands"] = config["commands"]
            gate.save(state)

        res = jobs.run(gate, root / "vivado.lock")
        self.assertEqual(res["phase"], "closed")
        self.assertEqual(gate.status()["baseline"], commit)
        report_item = summary(gate)
        self.assertEqual(report_item["accepted_baseline_wns_ns"], "0.150")
        self.assertEqual(report_item["accepted_baseline_utilization"]["luts"], "850")

    def test_utilization_optimization_blocks_timing_regression_and_accepts_clean_gain(self):
        root, _, cand, artifacts, baseline, config, gate = self.make_repo({
            "workflow": "route",
            "allowed_paths": ["rtl/"],
            "methods": ["share muxes"],
            "acceptance": {
                "kind": "utilization",
                "target_resource": "luts",
                "min_reduction_pct": "10.0",
                "target_max": 800,
                "check_timing": True,
                "allow_timing_regression": False,
                "target_clock": "user_clk",
                "max_unconstrained": 0,
                "max_attempts": 2,
            },
            "commands": {"synth": ["true"], "route": ["true"]},
        })
        self.put(artifacts, "base_timing.rpt", timing_report("Routed", "0.100", "0.000", 0))
        self.put(artifacts, "base_util.rpt", util_report(1000))
        gate.init(baseline, "base_timing.rpt", "base_util.rpt")

        # 1. Verify utilization parser handles both 7-Series and UltraScale formats
        parsed_7s = policy.parse_utilization(artifacts / "base_util.rpt")
        self.assertEqual(parsed_7s["luts"]["used"], "1000")
        self.assertEqual(parsed_7s["bram"]["used"], "2")

        # 2. Direct assess_build: great LUT savings (750) but Hold violation (-0.05) MUST be rejected!
        bad_timing = gate.report(
            self.put(artifacts, "bad_hold.rpt", timing_report("Routed", "0.200", "0.000", 0, whs="-0.050")).name,
            "route",
        )[1]
        good_util = policy.parse_utilization(self.put(artifacts, "u750.rpt", util_report(750)))
        verdict, reason = policy.assess_build(
            gate.status()["baseline_metrics"], gate.status()["baseline_utilization"],
            bad_timing, good_util, config["acceptance"],
        )
        self.assertEqual(verdict, "miss")
        self.assertIn("hold", reason)

        # 3. Clean timing + 25% LUT reduction (1000 -> 750 <= target_max 800) closes!
        good_timing = gate.report(
            self.put(artifacts, "good_timing.rpt", timing_report("Routed", "0.120", "0.000", 0, whs="0.100")).name,
            "route",
        )[1]
        verdict2, _ = policy.assess_build(
            gate.status()["baseline_metrics"], gate.status()["baseline_utilization"],
            good_timing, good_util, config["acceptance"],
        )
        self.assertEqual(verdict2, "closed")

        # 4. Orca task prompt reflects utilization workflow instead of hardcoded timing copy
        action = gate.next_action()
        prompt = orca.spec(config, gate.status(), action)
        self.assertIn("resource optimization", prompt)
        self.assertIn("baseline_utilization", prompt)

    def test_example_configs_validate_cleanly(self):
        configs_dir = Path(__file__).resolve().parents[1] / "configs"
        for name in (
            "project.example.json",
            "bugfix-sim.example.json",
            "feature-dev.example.json",
            "area-optimization.example.json",
        ):
            with self.subTest(config=name):
                cfg = configuration(configs_dir / name)
                self.assertIn(cfg["workflow"], policy.WORKFLOWS)
                self.assertIn(policy.normalize_acceptance(cfg)["kind"], policy.ACCEPTANCE_KINDS)
