"""Validate evidence submitted by a trusted project integration."""

import hashlib
import json
from pathlib import Path
import subprocess


def read_json(path):
    value = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError("expected a JSON object")
    return value


def digest(path):
    with Path(path).open("rb") as stream:
        checksum = hashlib.sha256()
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            checksum.update(block)
    return checksum.hexdigest()


def local_file(directory, relative):
    root = Path(directory).resolve(strict=True)
    path = (root / relative).resolve(strict=True)
    if not path.is_relative_to(root) or not path.is_file() or path.stat().st_size == 0:
        raise ValueError(f"expected a nonempty artifact inside {root}: {relative}")
    return path


def git(directory, *args):
    result = subprocess.run(
        ["git", "-C", str(directory), *args], capture_output=True, check=False
    )
    if result.returncode:
        raise ValueError(f"Git {args[0]} failed: {result.stderr.decode(errors='replace').strip()}")
    return result.stdout.decode(errors="surrogateescape").rstrip("\n")


def checkout(directory, commit):
    if git(directory, "rev-parse", "HEAD") != commit:
        raise ValueError("worktree HEAD differs from the supplied commit")
    if git(directory, "status", "--porcelain", "--untracked-files=all"):
        raise ValueError("worktree has local changes")


def commit_within_paths(directory, base, commit, allowed_paths, *, allow_empty=False):
    checkout(directory, commit)
    git(directory, "merge-base", "--is-ancestor", base, commit)
    if git(directory, "rev-list", "--merges", f"{base}..{commit}"):
        raise ValueError("candidate contains a merge commit")
    paths = git(directory, "diff", "--name-only", "-z", "--no-renames", base, commit)
    if not paths:
        if allow_empty:
            return
        raise ValueError("candidate has an empty diff or changes outside allowed_paths")
    changed = paths.rstrip("\0").split("\0")
    if not all(
        any(path == prefix or (prefix.endswith("/") and path.startswith(prefix))
            for prefix in allowed_paths)
        for path in changed
    ):
        raise ValueError("candidate has an empty diff or changes outside allowed_paths")


def implementation(config, baseline, commit):
    allowed = config["allowed_paths"]
    if isinstance(allowed, dict):
        allowed = allowed["impl"]
    commit_within_paths(config["candidate_worktree"], baseline, commit, allowed)


def artifact(config, value):
    path = local_file(config["artifacts"], value)
    return {"path": str(path), "sha256": digest(path)}


def verify(config, state, action, receipt):
    info = artifact(config, receipt["artifact"])
    data = read_json(info["path"])
    for field, expected in (
        ("action_id", action["action_id"]),
        ("baseline", state["baseline"]),
        ("candidate", state["candidate"]),
        ("flow_id", config["flow_id"]),
    ):
        if data[field] != expected:
            raise ValueError(f"verification evidence does not match {field}")
    if data["exit_code"] != 0 or type(data["exit_code"]) is not int:
        raise ValueError("verification command failed")
    cases = data["cases"]
    counts = [cases[k] for k in ("planned", "passed", "failed", "skipped")]
    if any(type(count) is not int or count < 0 for count in counts):
        raise ValueError("invalid verification counts")
    if counts[0] == 0 or counts[0] != counts[1] or counts[2:] != [0, 0]:
        raise ValueError("verification requires all planned cases to pass")
    log = local_file(config["artifacts"], data["log"])
    if digest(log) != data["log_sha256"]:
        raise ValueError("simulation log digest mismatch")
    if config["simulation_pass_marker"] not in log.read_text(errors="replace").splitlines():
        raise ValueError("simulation pass marker missing")
    return info
