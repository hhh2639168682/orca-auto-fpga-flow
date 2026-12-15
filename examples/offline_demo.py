"""Offline Gate demo. All measurements are synthetic. No simulator or FPGA tools run."""

from contextlib import closing
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from fpga_agent_flow.evidence import digest, git
from fpga_agent_flow.gate import Gate, configuration


def timing_text(stage, wns, whs):
    tns, failures = (wns, 1) if wns.startswith("-") else ("0", 0)
    ths, hold = (whs, 1) if whs.startswith("-") else ("0", 0)
    row = f"{wns} {tns} {failures} 12 {whs} {ths} {hold} 12"
    return f"""| Design State : {stage}
4. checking unconstrained_internal_endpoints (0)
| Design Timing Summary
 WNS(ns) TNS(ns) Failing Total WHS(ns) THS(ns) Failing Total WPWS(ns) TPWS(ns) Failing Total
 ------- ------- ------- ----- ------- ------- ------- ----- -------- -------- ------- -----
 {row} 0.2 0 0 12
| Intra Clock Table
 user_clk {row}
| Inter Clock Table
"""


def demo(root):
    base, cand, files = (root / name for name in ("base", "candidate", "evidence"))
    files.mkdir()
    base.mkdir()
    git(base, "init", "-q")
    git(base, "config", "user.name", "Offline Demo")
    git(base, "config", "user.email", "demo@example.invalid")
    git(base, "config", "commit.gpgsign", "false")
    git(base, "config", "core.hooksPath", str(root / "no-hooks"))
    (base / "rtl").mkdir()
    (base / "rtl/demo.v").write_text("module demo(input a,b, output y); assign y=a&b; endmodule\n")
    git(base, "add", "rtl/demo.v")
    git(base, "commit", "-qm", "baseline")
    git(base, "worktree", "add", "--detach", str(cand), "HEAD")
    template = Path(__file__).resolve().parents[1] / "configs/project.example.json"
    cfg = json.loads(template.read_text(encoding="utf-8"))
    cfg.update(workspace="base", candidate_worktree="candidate", artifacts="evidence",
               flow_id="synthetic-demo", database="gate.db", commands={})
    config_path = root / "config.json"
    config_path.write_text(json.dumps(cfg), encoding="utf-8")
    gate = Gate(configuration(config_path))

    def save(name, data):
        path = files / name
        path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")
        return digest(path)

    def action(stage):
        item = gate.next_action()
        if item["stage"] != stage:
            raise RuntimeError(f"Expected {stage}, got {item['stage']}")
        return item["action_id"]

    def worker(stage, commit=None):
        key = action(stage)
        ids = dict(task_id="task-" + key, dispatch_id="dispatch-" + key, run_id="run-" + key)
        gate.register_dispatch(key, ids)
        artifact = key + ".txt"
        if stage == "verify":
            artifact = key + ".json"
            log = key + ".log"
            save(artifact, dict(action_id=key, baseline=gate.status()["baseline"],
                                candidate=commit, flow_id=cfg["flow_id"], exit_code=0,
                                cases=dict(planned=1, passed=1, failed=0, skipped=0),
                                log=log, log_sha256=save(log, cfg["simulation_pass_marker"] + "\n")))
        else:
            save(artifact, f"Synthetic {stage} delivery for {key}\n")
        gate.record_worker(dict(**ids, event_id=key, action_id=key, stage=stage,
                                outcome="done", candidate=commit, artifact=artifact,
                                verdict="approve" if stage == "review" else None))

    def build(stage, commit, wns, whs):
        key = action(stage)
        gate.register_build(key, key)
        state = "Synthesized" if stage == "synth" else "Routed"
        name = key + ".rpt"
        checksum = save(name, f"Synthetic job {key}\n" + timing_text(state, wns, whs))
        return gate.record_report(dict(event_id=key, action_id=key, job_id=key, stage=stage,
                                       candidate=commit, flow_id=cfg["flow_id"], exit_code=0,
                                       report=name, report_sha256=checksum))

    with closing(gate.db):
        save("baseline.rpt", timing_text("Routed", "-0.500", "0.10"))
        gate.init(git(base, "rev-parse", "HEAD"), "baseline.rpt")
        print("OFFLINE DEMO | Real Git and SQLite, simulated workers and measurements")
        print("Baseline WNS = -0.500 ns. Minimum gain = 0.100 ns.")
        scenarios = [("-0.200", "-0.02", "miss"), ("-0.400", "0.10", "accepted"),
                     ("0.010", "0.10", "closed")]
        for i, (wns, whs, expected) in enumerate(scenarios, 1):
            if i > 1:
                for tree in (base, cand):
                    git(tree, "checkout", "-q", "--detach", gate.status()["baseline"])
                gate.resume(f"round-{i}", "next-round")
            worker("plan")
            worker("review")
            gate.candidate_created(f"candidate-{i}", action("candidate"))
            # Comment-only edits identify each demo commit. Timing values are fixtures.
            with (cand / "rtl/demo.v").open("a") as rtl:
                rtl.write(f"// simulated candidate {i}\n")
            git(cand, "commit", "-qam", f"candidate {i}")
            commit = git(cand, "rev-parse", "HEAD")
            for stage in ("impl", "tb", "verify"):
                worker(stage, commit)
            gate.approval(f"approval-{i}", action("approval"), True)
            build("synth", commit, "-0.100", "0.10")
            result = build("route", commit, wns, whs)
            print(f"Round {i} | WNS {wns:>6} | WHS {whs:>5} | {result['phase']:8} | {result['reason']}")
            if result["phase"] != expected:
                raise RuntimeError(f"Expected {expected}, received {result['phase']}")


if __name__ == "__main__":
    with TemporaryDirectory(prefix="fpga-flow-") as directory:
        demo(Path(directory).resolve())
