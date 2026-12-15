"""Persistent action claims, event replay and engineering state transitions."""

from contextlib import contextmanager
import json
from pathlib import Path
import sqlite3
import time
from uuid import uuid4

from . import evidence, policy, timing

WORKERS = ("plan", "review", "impl", "tb", "verify")
BUILDS = ("synth", "route")
ACTIONS = (*WORKERS, "candidate", "approval", *BUILDS)
NEXT = policy.PIPELINE_NEXT["route"]


def configuration(path):
    path = Path(path).resolve(strict=True)
    cfg = evidence.read_json(path)
    for name in ("workspace", "candidate_worktree", "artifacts", "database"):
        cfg[name] = str((path.parent / cfg[name]).resolve())
    if cfg["workspace"] == cfg["candidate_worktree"]:
        raise ValueError("use separate baseline and candidate worktrees")
    if not cfg["flow_id"] or not cfg["simulation_pass_marker"]:
        raise ValueError("flow_id and simulation_pass_marker are required")
    for role in WORKERS:
        settings = cfg["agents"][role]
        if not settings["agent"] or (settings.get("effort") and not settings.get("model")):
            raise ValueError(f"bad Orca agent settings for {role}")
    cfg["workflow"] = cfg.get("workflow", "route")
    acceptance = policy.normalize_acceptance(cfg)
    if "acceptance" in cfg:
        cfg["acceptance"] = acceptance
    policy.validate_allowed_paths(cfg["allowed_paths"])
    if "methods" not in cfg and acceptance["kind"] != "timing":
        cfg["methods"] = ["default"]
    methods = cfg["methods"]
    if (not isinstance(methods, list) or not methods
            or any(not isinstance(value, str) or not value.strip() for value in methods)
            or len(set(methods)) != len(methods)):
        raise ValueError("invalid methods")
    for method in methods:
        if len(method.strip()) > 200:
            raise ValueError("method names must be at most 200 characters")
    claim_seconds = cfg.get("claim_seconds", 3600)
    if type(claim_seconds) is not int or claim_seconds < 1:
        raise ValueError("invalid timing limit or claim duration")
    return cfg


def encoded(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False)


class Gate:
    def __init__(self, config, *, readonly=False):
        self.config = config
        path = Path(config["database"])
        if readonly:
            self.db = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=30)
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, isolation_level=None, timeout=30)
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS state (id INTEGER PRIMARY KEY CHECK (id = 1), body TEXT);
            CREATE TABLE IF NOT EXISTS events (id TEXT PRIMARY KEY, input TEXT, output TEXT);
            CREATE TABLE IF NOT EXISTS reports (sha256 TEXT PRIMARY KEY);
            CREATE TABLE IF NOT EXISTS trials (baseline TEXT, method TEXT, candidate TEXT,
                                               PRIMARY KEY (baseline, method, candidate));
        """)

    @contextmanager
    def transaction(self):
        self.db.execute("BEGIN IMMEDIATE")
        try:
            yield
            self.db.commit()
        except BaseException:
            self.db.rollback()
            raise

    def save(self, state):
        self.db.execute("INSERT OR REPLACE INTO state VALUES (1, ?)", (encoded(state),))

    def _acceptance(self):
        return policy.normalize_acceptance(self.config)

    def settings(self):
        data = {key: self.config[key] for key in (
            "workspace", "candidate_worktree", "artifacts", "flow_id", "simulation_pass_marker",
            "allowed_paths", "methods",
        )}
        data["workflow"] = policy.workflow_of(self.config)
        data["acceptance"] = self._acceptance()
        if "timing" in self.config:
            data["timing"] = self.config["timing"]
        return data

    def status(self):
        row = self.db.execute("SELECT body FROM state WHERE id = 1").fetchone()
        if row is None:
            raise ValueError("initialize the project first")
        state = json.loads(row[0])
        if state["settings"] != self.settings():
            raise ValueError("engineering policy changed since initialization")
        return state

    def init(self, baseline, report=None, utilization_report=None):
        with self.transaction():
            if self.db.execute("SELECT 1 FROM state").fetchone():
                raise ValueError("project already initialized")
            acceptance = self._acceptance()
            final_stage = policy.final_build_stage(self.config)
            evidence.checkout(self.config["workspace"], baseline)

            info, metrics = None, None
            util_info, util_metrics = None, None

            if report is not None:
                if final_stage is None:
                    raise ValueError("sim workflow does not accept a baseline build report")
                if acceptance["kind"] == "utilization" and not acceptance["check_timing"] and utilization_report is None:
                    util_info, util_metrics = self.utilization_report(report)
                else:
                    info, metrics = self.report(report, final_stage)
                    target_clock = acceptance.get("target_clock")
                    if target_clock:
                        target = metrics["clocks"].get(target_clock)
                        if not target or not target["total"]:
                            raise ValueError("baseline report has no measured setup endpoints for target clock")
            elif policy.requires_baseline_timing(acceptance):
                raise ValueError("baseline report is required for this acceptance policy")

            if utilization_report is not None:
                if final_stage is None:
                    raise ValueError("sim workflow does not accept a baseline utilization report")
                util_info, util_metrics = self.utilization_report(utilization_report)
            elif util_metrics is None and policy.requires_baseline_utilization(acceptance):
                if info is not None:
                    try:
                        util_metrics = policy.parse_utilization(info["path"])
                    except ValueError as error:
                        raise ValueError(
                            "baseline utilization report is required for this acceptance policy"
                        ) from error
                else:
                    raise ValueError("baseline utilization report is required for this acceptance policy")

            state = dict(
                settings=self.settings(), phase="plan", baseline=baseline,
                baseline_report=info, baseline_metrics=metrics,
                baseline_utilization_report=util_info, baseline_utilization=util_metrics,
                candidate=None, claim=None, round=1, method_index=0,
                misses=0, deliveries={}, last_result=None, reason=None,
            )
            if info is not None:
                self.reserve_report(info["sha256"])
            if util_info is not None and (info is None or util_info["sha256"] != info["sha256"]):
                self.reserve_report(util_info["sha256"])
            self.save(state)
            return state

    def should_tick(self):
        state = self.status()
        return state["phase"] in WORKERS and state["claim"] is None

    def next_action(self):
        with self.transaction():
            state = self.status()
            if state["claim"]:
                claim = state["claim"]
                return dict(claim, replayed=True, expired=time.time() >= claim["expires_at"])
            if state["phase"] not in ACTIONS:
                return dict(stage=state["phase"], reason=state["reason"])
            if state["phase"] in ("plan", "review"):
                evidence.checkout(self.config["workspace"], state["baseline"])
            claim = dict(
                action_id=uuid4().hex, stage=state["phase"], round=state["round"],
                baseline=state["baseline"], candidate=state["candidate"],
                method=self.config["methods"][state["method_index"]],
                baseline_report=state["baseline_report"],
                expires_at=int(time.time()) + self.config.get("claim_seconds", 3600),
            )
            if state["phase"] == "approval":
                claim["commands"] = self.config.get("commands", {})
            state["claim"] = claim
            self.save(state)
            return dict(claim, replayed=False)

    def event(self, event_id, payload, operate):
        if not isinstance(event_id, str) or not event_id.strip():
            raise ValueError("event_id is required")
        with self.transaction():
            state = self.status()
            raw = encoded(payload)
            prior = self.db.execute(
                "SELECT input, output FROM events WHERE id = ?", (event_id,)
            ).fetchone()
            if prior:
                if prior[0] != raw:
                    raise ValueError("event_id already used with different content")
                return dict(json.loads(prior[1]), replayed=True)
            result = operate(state)
            self.db.execute("INSERT INTO events VALUES (?, ?, ?)", (event_id, raw, encoded(result)))
            self.save(state)
            return dict(result, replayed=False)

    @staticmethod
    def claim(state, action_id, stages):
        claim = state["claim"]
        if not claim or action_id != claim["action_id"] or claim["stage"] not in stages:
            raise ValueError("receipt does not belong to the current action and stage")
        return claim

    def phase(self, state, phase, reason=None):
        state.update(phase=phase, reason=reason, claim=None)
        return {"phase": phase, "round": state["round"], "reason": reason}

    def register_dispatch(self, action_id, identity):
        with self.transaction():
            state = self.status()
            action = self.claim(state, action_id, WORKERS)
            expected = {key: identity[key] for key in ("task_id", "dispatch_id", "run_id")}
            if any(not isinstance(value, str) or not value for value in expected.values()):
                raise ValueError("Orca task, dispatch and run IDs are required")
            if action.get("orca", expected) != expected:
                raise ValueError("action is already bound to another Orca dispatch")
            action["orca"] = expected
            state["last_dispatch"] = time.time()
            self.save(state)
            return expected

    def _record_trial(self, state, verdict, reason, result_body, *,
                      baseline_report=None, baseline_metrics=None,
                      baseline_utilization_report=None, baseline_utilization=None):
        method = self.config["methods"][state["method_index"]]
        identity = (state["baseline"], method, state["candidate"])
        if self.db.execute(
            "SELECT 1 FROM trials WHERE baseline=? AND method=? AND candidate=?", identity
        ).fetchone():
            raise ValueError("candidate already measured against this baseline and method")
        self.db.execute("INSERT INTO trials VALUES (?, ?, ?)", identity)
        state["last_result"] = dict(verdict=verdict, reason=reason, **result_body)
        if verdict in ("accepted", "closed"):
            state.update(baseline=state["candidate"], misses=0)
            if baseline_report is not None:
                state["baseline_report"] = baseline_report
            if baseline_metrics is not None:
                state["baseline_metrics"] = baseline_metrics
            if baseline_utilization_report is not None:
                state["baseline_utilization_report"] = baseline_utilization_report
            if baseline_utilization is not None:
                state["baseline_utilization"] = baseline_utilization
            return self.phase(state, verdict, reason)
        state["misses"] += 1
        if state["misses"] >= self._acceptance()["max_attempts"]:
            state["method_index"] += 1
            state["misses"] = 0
        next_phase = "exhausted" if state["method_index"] == len(self.config["methods"]) else "miss"
        return self.phase(state, next_phase, reason)

    def record_worker(self, receipt):
        def apply(state):
            stage = receipt["stage"]
            action = self.claim(state, receipt["action_id"], WORKERS)
            if stage != action["stage"]:
                raise ValueError("worker stage differs from action")
            expected = action.get("orca")
            if not expected or any(receipt[key] != value for key, value in expected.items()):
                raise ValueError("worker receipt must match the registered Orca identity")
            if receipt["outcome"] == "failed":
                state["failed_stage"] = stage
                return self.phase(state, "blocked", "worker failed")
            if receipt["outcome"] != "done":
                raise ValueError("invalid worker outcome")

            tb_paths = policy.allowed_paths_for(self.config, "tb")
            tb_can_commit = stage == "tb" and bool(tb_paths)
            if stage != "impl" and not tb_can_commit and action["candidate"] and receipt["candidate"] != action["candidate"]:
                raise ValueError("worker receipt has the wrong candidate")

            if stage == "impl":
                evidence.implementation(self.config, state["baseline"], receipt["candidate"])
                state["candidate"] = receipt["candidate"]
            elif stage == "tb":
                supplied = receipt.get("candidate") or state["candidate"]
                if tb_can_commit and supplied != state["candidate"]:
                    evidence.commit_within_paths(
                        self.config["candidate_worktree"], state["candidate"], supplied, tb_paths
                    )
                    state["candidate"] = supplied
                else:
                    evidence.checkout(self.config["candidate_worktree"], state["candidate"])
            elif stage == "verify":
                evidence.checkout(self.config["candidate_worktree"], state["candidate"])

            if stage == "verify":
                info = evidence.verify(self.config, state, action, receipt)
            else:
                info = evidence.artifact(self.config, receipt["artifact"])

            if stage == "review":
                verdict = receipt["verdict"]
                if verdict not in ("approve", "approve_with_conditions", "reject"):
                    raise ValueError("invalid review verdict")
                state["deliveries"][stage] = dict(info, verdict=verdict)
                if verdict == "reject":
                    return self.phase(state, "review_rejected", "review returned for revision")
                state["candidate"] = None
                return self.phase(state, "candidate")

            state["deliveries"][stage] = info
            if stage == "plan":
                state["deliveries"].pop("review", None)

            if stage == "verify" and policy.workflow_of(self.config) == "sim":
                proof = evidence.read_json(info["path"])
                verdict, reason = policy.assess_verification(proof, self._acceptance())
                return self._record_trial(
                    state, verdict, reason,
                    dict(report=info, cases=proof["cases"]),
                )

            return self.phase(state, policy.next_stage(self.config, stage))

        return self.event(receipt["event_id"], {"kind": "worker", **receipt}, apply)

    def candidate_created(self, event_id, action_id):
        def apply(state):
            self.claim(state, action_id, ("candidate",))
            candidate = self.config["candidate_worktree"]
            workspace = self.config["workspace"]
            if evidence.git(candidate, "rev-parse", "--path-format=absolute", "--git-common-dir") != (
                evidence.git(workspace, "rev-parse", "--path-format=absolute", "--git-common-dir")
            ):
                raise ValueError("candidate must be a worktree of the project repository")
            evidence.checkout(candidate, state["baseline"])
            state["candidate"] = state["baseline"]
            return self.phase(state, "impl")

        return self.event(event_id, dict(kind="candidate", action_id=action_id), apply)

    def approval(self, event_id, action_id, approve):
        def apply(state):
            action = self.claim(state, action_id, ("approval",))
            if time.time() >= action["expires_at"]:
                raise ValueError("approval expired")
            if approve:
                if action.get("commands") != self.config.get("commands", {}):
                    raise ValueError("build commands changed or missing from approval action")
                state["approved_commands"] = action["commands"]
                evidence.checkout(self.config["candidate_worktree"], state["candidate"])
                return self.phase(state, policy.next_stage(self.config, "approval"))
            state["failed_stage"] = "approval"
            return self.phase(state, "blocked", "build approval declined")

        return self.event(event_id, dict(kind="approval", action_id=action_id, approve=approve), apply)

    def report(self, relative, stage):
        info = evidence.artifact(self.config, relative)
        metrics = timing.parse(info["path"], stage)
        if evidence.digest(info["path"]) != info["sha256"]:
            raise ValueError("report changed while being parsed")
        return info, metrics

    def utilization_report(self, relative):
        info = evidence.artifact(self.config, relative)
        metrics = policy.parse_utilization(info["path"])
        if evidence.digest(info["path"]) != info["sha256"]:
            raise ValueError("utilization report changed while being parsed")
        return info, metrics

    def reserve_report(self, checksum):
        if self.db.execute("SELECT 1 FROM reports WHERE sha256 = ?", (checksum,)).fetchone():
            raise ValueError("timing report already registered")
        self.db.execute("INSERT INTO reports VALUES (?)", (checksum,))

    def record_report(self, receipt):
        def apply(state):
            stage = receipt["stage"]
            allowed_builds = policy.build_stages(self.config)
            action = self.claim(state, receipt["action_id"], allowed_builds)
            if (stage != action["stage"] or receipt["candidate"] != state["candidate"]
                    or receipt["flow_id"] != self.config["flow_id"]):
                raise ValueError("report receipt has the wrong stage, candidate or flow")
            launch = action.get("build")
            if not launch or launch["job_id"] != receipt["job_id"]:
                raise ValueError("report must match the registered build job")
            if type(receipt["exit_code"]) is not int:
                raise ValueError("exit_code must be an integer")
            if receipt["exit_code"] != 0:
                state["failed_stage"] = stage
                return self.phase(state, "blocked", receipt.get("reason") or "build failed")
            evidence.checkout(self.config["candidate_worktree"], state["candidate"])
            verification = state["deliveries"]["verify"]
            if evidence.digest(verification["path"]) != verification["sha256"]:
                raise ValueError("verification record changed after acceptance")
            proof = evidence.read_json(verification["path"])
            log = evidence.local_file(self.config["artifacts"], proof["log"])
            if evidence.digest(log) != proof["log_sha256"]:
                raise ValueError("simulation log changed after acceptance")
            if stage == "route":
                synthesis = state["deliveries"]["synth"]
                if evidence.digest(synthesis["path"]) != synthesis["sha256"]:
                    raise ValueError("synthesis report changed after registration")

            acceptance = self._acceptance()
            final_stage = policy.final_build_stage(self.config)
            util_only = acceptance["kind"] == "utilization" and not acceptance["check_timing"]

            info, metrics = None, None
            util_info, util_metrics = None, None

            if util_only and stage == final_stage and not receipt.get("utilization_report"):
                util_info, util_metrics = self.utilization_report(receipt["report"])
                if util_info["sha256"] != receipt["report_sha256"]:
                    raise ValueError("build report digest mismatch")
                self.reserve_report(util_info["sha256"])
                info = util_info
            else:
                info, metrics = self.report(receipt["report"], stage)
                if info["sha256"] != receipt["report_sha256"]:
                    raise ValueError("build report digest mismatch")
                self.reserve_report(info["sha256"])

            if stage != final_stage:
                state["deliveries"][stage] = info
                return self.phase(state, policy.next_stage(self.config, stage))

            if receipt.get("utilization_report"):
                util_info, util_metrics = self.utilization_report(receipt["utilization_report"])
                if util_info["sha256"] != receipt.get("utilization_report_sha256"):
                    raise ValueError("utilization report digest mismatch")
                if util_info["sha256"] != info["sha256"]:
                    self.reserve_report(util_info["sha256"])
            elif util_metrics is None and policy.needs_utilization_report(acceptance):
                try:
                    util_metrics = policy.parse_utilization(info["path"])
                except ValueError as error:
                    raise ValueError("utilization report is required by acceptance policy") from error

            previous = state.get("baseline_report")
            if previous is not None and evidence.digest(previous["path"]) != previous["sha256"]:
                raise ValueError("baseline report modified after registration")
            previous_util = state.get("baseline_utilization_report")
            if previous_util is not None and evidence.digest(previous_util["path"]) != previous_util["sha256"]:
                raise ValueError("baseline utilization report modified after registration")

            verdict, reason = policy.assess_build(
                state.get("baseline_metrics"),
                state.get("baseline_utilization"),
                metrics,
                util_metrics,
                acceptance,
            )
            result_body = dict(report=info)
            if metrics is not None:
                result_body.update(metrics)
            if util_metrics is not None:
                result_body["utilization"] = util_metrics
            if util_info is not None:
                result_body["utilization_report"] = util_info

            return self._record_trial(
                state, verdict, reason, result_body,
                baseline_report=info if metrics is not None else None,
                baseline_metrics=metrics,
                baseline_utilization_report=util_info,
                baseline_utilization=util_metrics,
            )

        return self.event(receipt["event_id"], {"kind": "report", **receipt}, apply)

    def register_build(self, action_id, job_id):
        with self.transaction():
            state = self.status()
            action = self.claim(state, action_id, policy.build_stages(self.config))
            if not isinstance(job_id, str) or not job_id.strip():
                raise ValueError("job_id is required")
            job = dict(job_id=job_id)
            if action.get("build", job) != job:
                raise ValueError("action is already bound to another job")
            action["build"] = job
            self.save(state)
            return job

    def recover(self, event_id, action_id, reason):
        def apply(state):
            action = self.claim(state, action_id, ACTIONS)
            return self.phase(state, action["stage"], reason)

        if not reason.strip():
            raise ValueError("record how the original task or process was settled")
        return self.event(event_id, dict(kind="recover", action_id=action_id, reason=reason), apply)

    def resume(self, event_id, operation):
        def apply(state):
            phase = state["phase"]
            if operation == "revise-review" and phase == "review_rejected":
                return self.phase(state, "plan")
            if operation == "reopen-verify" and phase == "blocked" and state.get("failed_stage") == "verify":
                return self.phase(state, "verify")
            if operation == "reopen-build" and phase == "blocked" and state.get("failed_stage") in policy.build_stages(self.config):
                return self.phase(state, state["failed_stage"])
            if operation == "request-review" and phase in {"candidate", "impl", "tb", "verify"}:
                if state["claim"]:
                    raise ValueError("settle the in-flight action before requesting review")
                if "plan" not in state["deliveries"]:
                    raise ValueError("review requires a registered plan")
                return self.phase(state, "review")
            if operation == "retry-worker" and phase == "blocked" and state.get("failed_stage") in WORKERS:
                return self.phase(state, state["failed_stage"])
            if operation == "abandon-build" and phase in {"blocked", "review_rejected"}:
                return self.phase(state, "miss", "candidate abandoned")
            if operation == "next-round" and phase in {"accepted", "miss"}:
                evidence.checkout(self.config["workspace"], state["baseline"])
                state.pop("approved_commands", None)
                state.update(round=state["round"] + 1, candidate=None, deliveries={}, last_result=None)
                return self.phase(state, "plan")
            raise ValueError(f"{operation} is unavailable in {phase}")

        return self.event(event_id, dict(kind=operation), apply)
