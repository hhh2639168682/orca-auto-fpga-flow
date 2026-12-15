"""Orca launch and receipt adapters for a single Linux host."""

from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import subprocess

from . import evidence, policy
from .gate import Gate, WORKERS


def command(*args, **kwargs):
    executable = os.environ.get("ORCA_CLI_COMMAND", "orca-ide")
    return subprocess.run(
        [executable, *args, "--environment", "local", "--json"], text=True,
        capture_output=True, check=False, timeout=120, **kwargs,
    )


@contextmanager
def scheduler_lock(path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def spec(config, state, action):
    stage = action["stage"]
    acceptance = policy.normalize_acceptance(config)
    workflow = policy.workflow_of(config)
    tb_paths = policy.allowed_paths_for(config, "tb")
    context = dict(
        action=action, workflow=workflow, acceptance=acceptance,
        allowed_paths=config["allowed_paths"], goal=config["goal"],
        flow_id=config["flow_id"], artifacts=config["artifacts"],
        deliveries=state["deliveries"],
    )
    if "timing" in config:
        context["timing"] = config["timing"]
    if state.get("baseline_metrics") is not None:
        context["baseline_metrics"] = state["baseline_metrics"]
    if state.get("baseline_utilization") is not None:
        context["baseline_utilization"] = state["baseline_utilization"]

    path = Path(config["artifacts"]) / "worker" / action["action_id"] / "result.json"
    plan_tasks = {
        "timing": "Read the baseline report and propose a same-cycle timing improvement. Record the intended change, risk and acceptance tests.",
        "verification": "Read the project goal and baseline repository, then propose the RTL/testbench change, risks and verification plan.",
        "signoff": "Read the project goal and baseline evidence, then propose the engineering change, risk analysis, verification plan and build signoff checks.",
        "utilization": "Read the baseline utilization and timing evidence, then propose a resource optimization without breaking functional equivalence or timing guardrails.",
    }
    tb_task = (
        "Prepare or update independent tests under the allowed testbench paths, commit only allowed testbench changes if needed, "
        "and return the full candidate commit (or keep it unchanged) along with test artifacts under the artifact directory."
        if tb_paths else
        "Prepare or identify the independent tests and store test artifacts under the artifact directory. Keep the candidate commit fixed."
    )
    tasks = {
        "plan": plan_tasks[acceptance["kind"]],
        "review": "Review the proposal independently. Set verdict to approve, approve_with_conditions, or reject.",
        "impl": "Implement the reviewed change in the assigned worktree. Commit only the allowed changes and return the full candidate commit.",
        "tb": tb_task,
        "verify": "Run the project's independent verification. Upload the JSON record and simulation log described by the project integration contract.",
    }
    return (
        tasks[stage] + "\n"
        "Follow the engineering constraints in the project instructions. "
        "Use engineering artifacts and earlier worker reports as evidence. "
        "Settle through Orca's worker_done mechanism after writing the result file. "
        "Reviewers and planners use the baseline checkout for reading. "
        "Deliver outputs under the artifact directory.\n"
        f"Write JSON to {path} with artifact (path relative to artifacts), "
        "candidate (full commit for implementation, or the assigned candidate), and verdict for review. "
        "For verification, write the evidence JSON to another artifact path and reference it from result.json.\n"
        "Context:\n" + json.dumps(context, ensure_ascii=False, indent=2)
    )


def dispatch(gates, lock_path, max_workers):
    if max_workers < 1:
        raise ValueError("max_workers must be positive")
    with scheduler_lock(lock_path):
        results = []
        for gate in gates:
            claim = gate.status()["claim"] or {}
            if claim.get("orca"):
                try:
                    sync(gate)
                except (ValueError, OSError, subprocess.SubprocessError, KeyError) as error:
                    results.append(dict(action_id=claim["action_id"], status="reconcile", error=str(error)))
        states = [(gate, gate.status()) for gate in gates]
        active = sum(bool(s["claim"] and s["claim"]["stage"] in WORKERS) for _, s in states)
        for gate, state in sorted(states, key=lambda item: item[1].get("last_dispatch", 0)):
            if active >= max_workers:
                break
            if state["phase"] not in WORKERS or state["claim"]:
                continue
            action = gate.next_action()
            if action.get("replayed") or action.get("stage") not in WORKERS:
                continue
            try:
                results.append(launch(gate, state, action))
            except (ValueError, OSError, subprocess.SubprocessError, KeyError) as error:
                results.append(dict(action_id=action["action_id"], status="reconcile", error=str(error)))
            active += 1
        return results


def launch(gate, state, action):
    config = gate.config
    stage = action["stage"]
    role = config["agents"][stage]
    worktree = config["workspace"] if stage in ("plan", "review") else config["candidate_worktree"]
    directory = Path(config["artifacts"]) / "worker" / action["action_id"]
    directory.mkdir(parents=True, exist_ok=True)
    task_spec = directory / "task.md"
    task_spec.write_text(spec(config, state, action), encoding="utf-8")
    args = [
        "orchestration", "worker-start", "--spec-file", str(task_spec),
        "--task-title", f"{stage} {action['action_id']}", "--worktree", f"path:{worktree}",
        "--agent", role["agent"],
    ]
    for flag in ("model", "effort"):
        if role.get(flag):
            args.extend((f"--{flag}", role[flag]))
    if config.get("orca_item"):
        args.extend(("--item", str(config["orca_item"])))
    response = command(*args, cwd=config["workspace"])
    (directory / "launch.json").write_text(response.stdout, encoding="utf-8")
    if response.returncode:
        raise ValueError("Orca launch failed or is unconfirmed. Inspect the saved launch response")
    payload = json.loads(response.stdout)
    if payload.get("ok") is not True:
        raise ValueError("Orca launch was not acknowledged")
    result = payload["result"]
    identity = {f"{key}_id": result[f"{key}Id"] for key in ("task", "dispatch", "run")}
    gate.register_dispatch(action["action_id"], identity)
    return {"action_id": action["action_id"], **identity}


def sync(gate):
    state = gate.status()
    action = state["claim"] or {}
    identity = action.get("orca")
    if not identity:
        return {"status": "no bound worker"}
    response = command(
        "orchestration", "inbox", "--terminal", f"run:{identity['run_id']}", "--full", "--limit", "200",
        cwd=gate.config["workspace"],
    )
    if response.returncode:
        raise ValueError("Orca inbox query failed")
    return import_inbox(gate, json.loads(response.stdout))


def import_inbox(gate, data):
    action = gate.status()["claim"] or {}
    identity = action.get("orca")
    if not identity:
        return {"status": "no bound worker"}
    if data.get("ok") is not True:
        raise ValueError("Orca inbox returned an error")
    matches = []
    for item in data["result"]["messages"]:
        if (item.get("type") != "worker_done" or item.get("run_id") != identity["run_id"]
                or not item.get("delivered_at") or not item.get("id") or not item.get("from_handle")):
            continue
        payload = item.get("payload")
        if isinstance(payload, str):
            payload = json.loads(payload)
        if (isinstance(payload, dict) and payload.get("taskId") == identity["task_id"]
                and payload.get("dispatchId") == identity["dispatch_id"]):
            matches.append((item["id"], payload.get("outcome")))
    if not matches:
        return {"status": "awaiting worker_done", "action_id": action["action_id"]}
    if len(set(matches)) != 1:
        raise ValueError("multiple formal completions for the same dispatch")
    event_id, outcome = matches[0]
    if outcome == "succeeded":
        path = f"worker/{action['action_id']}/result.json"
        worker = evidence.read_json(evidence.local_file(gate.config["artifacts"], path))
    elif outcome in ("failed", "cancelled", "canceled"):
        worker = {}
    else:
        raise ValueError(f"unexpected Orca completion outcome: {outcome}")
    return gate.record_worker(dict(
        **identity, event_id=event_id, action_id=action["action_id"], stage=action["stage"],
        outcome="done" if outcome == "succeeded" else "failed",
        **{key: worker.get(key) for key in ("artifact", "candidate", "verdict")},
    ))


def open_gates(paths, *, readonly=False):
    from .gate import configuration

    configs = [configuration(path) for path in paths]
    for name in ("database", "candidate_worktree", "artifacts"):
        if len({config[name] for config in configs}) != len(configs):
            raise ValueError(f"each experiment needs a separate {name}")
    return [Gate(config, readonly=readonly) for config in configs]
