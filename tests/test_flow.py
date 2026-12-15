import concurrent.futures
from contextlib import closing
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from fpga_agent_flow import evidence, jobs, orca, timing
from fpga_agent_flow.cli import summary
from fpga_agent_flow.gate import Gate, configuration


def report(stage, wns, tns, failures, whs="0.1"):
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


class FlowTests(unittest.TestCase):
    def setUp(self):
        sandbox = tempfile.TemporaryDirectory()
        self.addCleanup(sandbox.cleanup)
        self.root = root = Path(sandbox.name)
        self.work = root / "baseline"
        self.work.mkdir()
        self.candidate = root / "candidate"
        evidence.git(self.work, "init", "-q")
        evidence.git(self.work, "config", "user.name", "Example")
        evidence.git(self.work, "config", "user.email", "example@example.invalid")
        (self.work / "design").mkdir()
        (self.work / "design/source.txt").write_text("baseline\n")
        evidence.git(self.work, "add", ".")
        evidence.git(self.work, "commit", "-qm", "baseline")
        self.baseline = evidence.git(self.work, "rev-parse", "HEAD")
        evidence.git(self.work, "worktree", "add", "-qd", str(self.candidate), self.baseline)
        self.artifacts = root / "artifacts"
        self.artifacts.mkdir()
        self.put("baseline.rpt", report("Routed", "-0.5", "-1.0", 3))
        cfg = json.loads((Path(__file__).parents[1] / "configs/project.example.json").read_text())
        cfg.update(workspace="baseline", candidate_worktree="candidate", artifacts="artifacts",
                   allowed_paths=["design/"], database="state.sqlite3")
        path = root / "project.json"
        path.write_text(json.dumps(cfg))
        self.config = configuration(path)
        self.gate = Gate(self.config)
        self.addCleanup(self.gate.db.close)
        self.gate.init(self.baseline, "baseline.rpt")
        self.put("work.txt", "engineering evidence\n")

    def put(self, relative, content):
        path = self.artifacts / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content if isinstance(content, str) else json.dumps(content))
        return path

    def action(self, stage):
        action = self.gate.next_action()
        self.assertEqual(action["stage"], stage)
        return action["action_id"]

    def worker(self, stage, candidate=None, artifact="work.txt", verdict=None, outcome="done"):
        action = self.action(stage)
        identity = dict(task_id=f"task-{action}", dispatch_id=f"dispatch-{action}", run_id=f"run-{action}")
        self.gate.register_dispatch(action, identity)
        return dict(event_id=f"event-{action}", action_id=action, stage=stage, outcome=outcome,
                    **identity, candidate=candidate, artifact=artifact, verdict=verdict)

    def ready_for_build(self, *, approve=True):
        self.gate.record_worker(self.worker("plan"))
        self.gate.record_worker(self.worker("review", verdict="approve"))
        self.gate.candidate_created("candidate", self.action("candidate"))
        (self.candidate / "design/source.txt").write_text("candidate\n")
        evidence.git(self.candidate, "commit", "-qam", "candidate")
        commit = evidence.git(self.candidate, "rev-parse", "HEAD")
        self.gate.record_worker(self.worker("impl", candidate=commit))
        self.gate.record_worker(self.worker("tb", candidate=commit))
        failed = self.worker("verify", candidate=commit, outcome="failed")
        self.assertEqual(self.gate.record_worker(failed)["phase"], "blocked")
        self.gate.resume("reopen", "reopen-verify")
        receipt = self.worker("verify", candidate=commit, artifact="verify.json")
        log = self.put("xsim.log", "FPGA_FLOW_PASS\n")
        self.put("verify.json", dict(
            action_id=receipt["action_id"], baseline=self.baseline, candidate=commit,
            flow_id=self.config["flow_id"], exit_code=0,
            cases=dict(planned=2, passed=2, failed=0, skipped=0),
            log="xsim.log", log_sha256=evidence.digest(log),
        ))
        self.gate.record_worker(receipt)
        if approve:
            self.gate.approval("operator-approval", self.action("approval"), True)
        return commit

    def build_receipt(self, stage, commit, content):
        action = self.action(stage)
        job = f"job-{action}"
        relative = f"reports/{action}.rpt"
        file = self.put(relative, content)
        self.gate.register_build(action, job)
        return dict(event_id=f"result-{action}", stage=stage, action_id=action, candidate=commit,
                    job_id=job, flow_id=self.config["flow_id"], exit_code=0,
                    report=relative, report_sha256=evidence.digest(file))

    def test_round_and_routed_acceptance(self):
        commit = self.ready_for_build()
        synth = self.build_receipt("synth", commit, report("Synthesized", "-0.2", "-0.4", 2))
        self.assertEqual(self.gate.record_report(synth)["phase"], "route")
        self.assertIsNone(summary(self.gate)["current_candidate_wns_ns"])
        route = self.build_receipt("route", commit, report("Routed", "-0.25", "-0.5", 2))
        with self.assertRaisesRegex(ValueError, "wrong stage, candidate or flow"):
            self.gate.record_report(dict(route, candidate=self.baseline))
        with self.assertRaisesRegex(ValueError, "wrong stage, candidate or flow"):
            self.gate.record_report(dict(route, stage="synth"))
        with self.assertRaisesRegex(ValueError, "registered build job"):
            self.gate.record_report(dict(route, job_id="other"))
        self.assertEqual(self.gate.record_report(route)["phase"], "accepted")
        self.assertTrue(self.gate.record_report(route)["replayed"])
        with closing(Gate(self.config, readonly=True).db) as db:
            self.assertEqual(json.loads(db.execute("SELECT body FROM state").fetchone()[0])["baseline"], commit)

    def test_concurrent_claim(self):
        def take():
            gate = Gate(self.config)
            with closing(gate.db):
                return gate.next_action()
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as executor:
            claims = list(executor.map(lambda _: take(), range(8)))
        self.assertEqual(len({a["action_id"] for a in claims}), 1)
        self.assertEqual(sum(not a["replayed"] for a in claims), 1)

    def test_review_and_replay(self):
        receipt = self.worker("plan")
        self.gate.record_worker(receipt)
        self.assertTrue(self.gate.record_worker(receipt)["replayed"])
        with self.assertRaisesRegex(ValueError, "event_id"):
            self.gate.record_worker(dict(receipt, outcome="failed"))
        data = self.worker("review", verdict="reject")
        with self.assertRaisesRegex(ValueError, "registered Orca identity"):
            self.gate.record_worker(dict(data, dispatch_id="different"))
        self.gate.record_worker(data)
        self.assertTrue(summary(self.gate)["operator_action"])
        self.assertEqual(self.gate.resume("revise", "revise-review")["phase"], "plan")

    def test_orca_binding_and_inbox(self):
        response = SimpleNamespace(returncode=0, stdout=json.dumps(dict(
            ok=True, result=dict(taskId="task", dispatchId="dispatch", runId="run", state="ready")
        )))
        with patch("fpga_agent_flow.orca.command", return_value=response):
            items = orca.dispatch([self.gate], self.root / "dispatch.lock", 1)
        self.assertEqual(len(items), 1)
        action = items[0]["action_id"]
        self.put(f"worker/{action}/result.json", dict(artifact="work.txt", candidate=None))
        item = dict(type="worker_done", id="message", run_id="run", from_handle="worker",
                    delivered_at="time", payload=dict(taskId="task", dispatchId="dispatch", outcome="succeeded"))
        self.assertEqual(orca.import_inbox(self.gate, dict(ok=True, result=dict(messages=[item])))["phase"], "review")

    def test_recover_waits_for_operator_and_rejects_late_action(self):
        first = self.action("plan")
        self.assertTrue(self.gate.next_action()["replayed"])
        self.gate.recover("recover", first, "original launch confirmed absent")
        second = self.action("plan")
        self.assertNotEqual(first, second)
        with self.assertRaisesRegex(ValueError, "current action"):
            self.gate.register_dispatch(first, dict(task_id="task", dispatch_id="dispatch", run_id="run"))

    def test_run_build_wrapper(self):
        import sys
        command = [sys.executable, "-c",
                   "import os; from pathlib import Path; Path(os.environ['FPGA_FLOW_TIMING_REPORT']).write_text("
                   + repr(report("Synthesized", "-0.2", "-0.4", 2)) + ")"]
        self.config["commands"]["synth"] = command
        self.ready_for_build()
        self.assertEqual(jobs.run(self.gate, self.root / "vivado.lock")["phase"], "route")
        self.assertEqual(len(list((self.artifacts / "build").glob("*/receipt.json"))), 1)

    def test_exact_min_gain(self):
        base = self.gate.status()["baseline_metrics"]
        for wns, expected in (("-0.400", "accepted"), ("-0.401", "miss")):
            result = timing.parse(self.put("new.rpt", report("Routed", wns, "-0.8", 2)), "route")
            for gain in (0.1, "0.100"):
                with self.subTest(wns=wns, gain=gain):
                    policy = dict(self.config["timing"], min_gain_ns=gain)
                    self.assertEqual(timing.assess(base, result, policy)[0], expected)

    def test_no_baseline_target_endpoints(self):
        self.put("empty.rpt", report("Routed", "0.1", "0", 0).replace(
            "user_clk 0.1 0 0 12", "user_clk 0.1 0 0 0"))
        other = Gate(dict(self.config, database=str(self.root / "other.sqlite3")))
        with closing(other.db), self.assertRaisesRegex(ValueError, "no measured setup"):
            other.init(self.baseline, "empty.rpt")

    def test_commands_changed_during_approval(self):
        self.ready_for_build(approve=False)
        action_id = self.action("approval")
        self.config["commands"]["route"].append("--different")
        with self.assertRaisesRegex(ValueError, "build commands changed"):
            self.gate.approval("changed", action_id, True)
        self.assertEqual(self.gate.status()["phase"], "approval")

    def test_commands_changed_after_approval(self):
        self.ready_for_build()
        self.config["commands"]["synth"].append("--different")
        with patch("fpga_agent_flow.jobs.subprocess.run") as run:
            with self.assertRaisesRegex(ValueError, "differ from approval"):
                jobs.run(self.gate, self.root / "vivado.lock")
            run.assert_not_called()
        self.assertIsNone(self.gate.status()["claim"])

    def test_hold_and_global_regression(self):
        base = self.gate.status()["baseline_metrics"]
        options = self.config["timing"]
        for wns, tns, whs in (("-0.2", "-0.5", "-0.02"), ("-0.6", "-0.8", "0.1")):
            file = self.put("result.rpt", report("Routed", wns, tns, 2, whs))
            self.assertEqual(timing.assess(base, timing.parse(file, "route"), options)[0], "miss")

    def test_changed_simulation_log_blocks_report(self):
        commit = self.ready_for_build()
        synth = self.build_receipt("synth", commit, report("Synthesized", "-0.2", "-0.4", 2))
        self.put("xsim.log", "changed\n")
        with self.assertRaisesRegex(ValueError, "simulation log changed"):
            self.gate.record_report(synth)
        self.assertEqual(self.gate.status()["phase"], "synth")

    def test_build_failure_can_reopen_without_timing_miss(self):
        commit = self.ready_for_build()
        receipt = self.build_receipt("synth", commit, report("Synthesized", "-0.2", "-0.4", 2))
        receipt["exit_code"] = 1
        self.assertEqual(self.gate.record_report(receipt)["phase"], "blocked")
        self.assertEqual(self.gate.resume("retry", "reopen-build")["phase"], "synth")
        self.assertEqual(self.gate.status()["misses"], 0)

    def test_disallowed_candidate_change(self):
        self.gate.record_worker(self.worker("plan"))
        self.gate.record_worker(self.worker("review", verdict="approve"))
        self.gate.candidate_created("candidate", self.action("candidate"))
        (self.candidate / "outside.txt").write_text("forbidden\n")
        evidence.git(self.candidate, "add", ".")
        evidence.git(self.candidate, "commit", "-qm", "outside allowed paths")
        commit = evidence.git(self.candidate, "rev-parse", "HEAD")
        with self.assertRaisesRegex(ValueError, "outside allowed_paths"):
            self.gate.record_worker(self.worker("impl", candidate=commit))
        self.assertEqual(self.gate.status()["phase"], "impl")

    def test_expired_approval(self):
        self.ready_for_build()
        state = self.gate.status()
        self.assertEqual(state["phase"], "synth")
        self.gate.phase(state, "approval")
        with self.gate.transaction():
            self.gate.save(state)
        action = self.action("approval")
        with patch("fpga_agent_flow.gate.time.time", return_value=float("inf")):
            with self.assertRaisesRegex(ValueError, "expired"):
                self.gate.approval("expired", action, True)

    def test_only_routed_miss_spends_last_method_budget(self):
        self.config["timing"]["max_attempts"] = 1
        self.config["methods"] = ["one method"]
        with self.gate.transaction():
            state = json.loads(self.gate.db.execute("SELECT body FROM state").fetchone()[0])
            state["settings"] = self.gate.settings()
            self.gate.save(state)
        commit = self.ready_for_build()
        synth = self.build_receipt("synth", commit, report("Synthesized", "-0.6", "-1.2", 4))
        self.gate.record_report(synth)
        self.assertEqual(self.gate.status()["misses"], 0)
        route = self.build_receipt("route", commit, report("Routed", "-0.5", "-1.0", 3))
        with self.assertRaisesRegex(ValueError, "already registered"):
            self.gate.record_report(route)
        altered = "fresh job heading\n" + report("Routed", "-0.5", "-1.0", 3)
        path = self.put(route["report"], altered)
        self.assertEqual(self.gate.record_report(
            dict(route, report_sha256=evidence.digest(path))
        )["phase"], "exhausted")
        self.assertEqual(self.gate.status()["baseline"], self.baseline)
