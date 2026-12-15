"""Command line for FPGA Agent Flow."""

import argparse
from contextlib import closing, ExitStack
from decimal import InvalidOperation
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import time

from . import evidence, jobs, orca, policy
from .gate import configuration, Gate

RESUME = (
    "request-review", "revise-review", "reopen-verify", "reopen-build",
    "retry-worker", "abandon-build", "next-round",
)
READ_ONLY = ("status", "should-tick", "precheck", "hourly-report")


def parser():
    root = argparse.ArgumentParser(description=__doc__)
    root.add_argument("--config", action="append", type=Path, required=True)
    sub = root.add_subparsers(dest="command", required=True)
    init = sub.add_parser("init")
    init.add_argument("--baseline", required=True)
    init.add_argument("--report", default=None)
    init.add_argument("--utilization-report", default=None)
    for name in ("status", "should-tick", "next-action", "orca-sync", "precheck", "hourly-report"):
        sub.add_parser(name)
    for name in ("record-worker", "record-report", "orca-inbox"):
        sub.add_parser(name).add_argument("file", type=Path)
    for name in (*RESUME, "candidate-created", "apply-decision", "recover"):
        cmd = sub.add_parser(name)
        cmd.add_argument("--event-id", required=True)
        if name not in RESUME:
            cmd.add_argument("--action-id", required=True)
        if name == "apply-decision":
            cmd.add_argument("decision", choices=("approve", "decline"))
        if name == "recover":
            cmd.add_argument("--reason", required=True)
    for name in ("run-build", "orca-tick"):
        cmd = sub.add_parser(name)
        cmd.add_argument("--lock", type=Path, required=True)
        if name == "orca-tick":
            cmd.add_argument("--max-workers", type=int, default=4)
    build = sub.add_parser("register-build")
    build.add_argument("--action-id", required=True)
    build.add_argument("--job-id", required=True)
    launch = sub.add_parser("register-dispatch")
    launch.add_argument("--action-id", required=True)
    for name in ("task-id", "dispatch-id", "run-id"):
        launch.add_argument(f"--{name}", required=True)
    return root


def summary(gate):
    state = gate.status()
    claim = state["claim"]
    result = state["last_result"]
    acceptance = policy.normalize_acceptance(gate.config)
    base_metrics = state.get("baseline_metrics") or {}
    finished = state["phase"] in {"accepted", "closed", "miss", "exhausted"}
    item = dict(
        project=gate.config["flow_id"],
        workflow=policy.workflow_of(gate.config),
        acceptance=acceptance["kind"],
        round=state["round"], stage=state["phase"],
        accepted_baseline_wns_ns=base_metrics.get("wns"),
        current_candidate_wns_ns=(result.get("wns") if result and finished else None),
        action_id=claim["action_id"] if claim else None,
        operator_action=(state["phase"] in {"approval", "candidate", "synth", "route", "blocked",
                                            "review_rejected"}
                         or bool(claim and claim["expires_at"] <= time.time())),
        note=state["reason"],
    )
    if state.get("baseline_utilization") is not None:
        item["accepted_baseline_utilization"] = {
            k: v["used"] for k, v in state["baseline_utilization"].items()
        }
    if result and finished and result.get("utilization") is not None:
        item["current_candidate_utilization"] = {
            k: v["used"] for k, v in result["utilization"].items()
        }
    return item


def execute(args, gates):
    name = args.command
    if name == "precheck":
        return {"tick": any(
            g.should_tick() or bool((g.status()["claim"] or {}).get("orca"))
            for g in gates
        )}
    if name == "hourly-report":
        return {"projects": [summary(g) for g in gates]}
    if name == "orca-tick":
        return {"dispatches": orca.dispatch(gates, args.lock.resolve(), args.max_workers)}
    gate, = gates
    if name == "init":
        return gate.init(args.baseline, args.report, args.utilization_report)
    if name == "status":
        return gate.status()
    if name == "should-tick":
        return {"tick": gate.should_tick()}
    if name == "next-action":
        return gate.next_action()
    if name == "record-worker":
        return gate.record_worker(evidence.read_json(args.file))
    if name == "record-report":
        return gate.record_report(evidence.read_json(args.file))
    if name == "orca-inbox":
        return orca.import_inbox(gate, evidence.read_json(args.file))
    if name == "orca-sync":
        return orca.sync(gate)
    if name == "run-build":
        return jobs.run(gate, args.lock.resolve())
    if name == "register-build":
        return gate.register_build(args.action_id, args.job_id)
    if name == "register-dispatch":
        return gate.register_dispatch(args.action_id, vars(args))
    if name == "candidate-created":
        return gate.candidate_created(args.event_id, args.action_id)
    if name == "apply-decision":
        return gate.approval(args.event_id, args.action_id, args.decision == "approve")
    if name == "recover":
        return gate.recover(args.event_id, args.action_id, args.reason)
    return gate.resume(args.event_id, name)


def main():
    args = parser().parse_args()
    try:
        if len(args.config) > 1 and args.command not in ("precheck", "hourly-report", "orca-tick"):
            raise ValueError("this command accepts exactly one project config")
        with ExitStack() as stack:
            gates = orca.open_gates(args.config, readonly=args.command in READ_ONLY)
            for gate in gates:
                stack.enter_context(closing(gate.db))
            result = execute(args, gates)
        print(json.dumps({"ok": True, "result": result}, ensure_ascii=False, indent=2))
        return int(args.command in {"precheck", "should-tick"} and not result["tick"])
    except (ValueError, KeyError, TypeError, InvalidOperation, OSError, sqlite3.Error,
            subprocess.SubprocessError) as error:
        print(json.dumps({"ok": False, "error": str(error)}, ensure_ascii=False), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
