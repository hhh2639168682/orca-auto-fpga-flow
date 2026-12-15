"""Run the same self-checking testbench against both revisions."""

import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

# --mock is a replay of one fixed example. Never replay it for edited sources.
FIXTURES = {
    "baseline": "649777f99d1eefa61eec2dc4c5664b72fbcf36079b46a24504c68a59db6a1490",
    "candidate": "b36b34f4480d94da0f136c7c1b621951f72663b63c8b830537a032e74b0bbbcd",
    "testbench": "27d252fd534a992f919d415777cbf2a96ffa20aee91c60b43f228bcc5bf177fe",
}


def simulate(rtl, tb, binary):
    compile_result = subprocess.run(
        ["iverilog", "-g2012", "-s", "tb_prio_encoder64", "-o", str(binary), str(rtl), str(tb)],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=60,
    )
    if compile_result.returncode:
        raise RuntimeError("Icarus compilation failed\n" + compile_result.stdout)
    result = subprocess.run(["vvp", str(binary)], stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True, timeout=60)
    text = result.stdout
    summaries = re.findall(r"^CASES .*?$", text, re.MULTILINE)
    if (result.returncode or summaries != ["CASES planned=76 passed=76 failed=0 skipped=0"]
            or text.splitlines().count("FPGA_FLOW_PASS") != 1 or "FPGA_FLOW_FAIL" in text):
        raise RuntimeError("RTL simulation failed\n" + text)
    return compile_result.stdout + text


def verify(base, candidate, out, mock=False):
    files = {"baseline": base / "rtl/prio_encoder64.v",
             "candidate": candidate / "rtl/prio_encoder64.v",
             "testbench": base / "tb/tb_prio_encoder64.v"}
    if mock:
        for name, path in files.items():
            if hashlib.sha256(path.read_text(encoding="utf-8").encode()).hexdigest() != FIXTURES[name]:
                raise ValueError(f"Modified {name} fixture. Use real Icarus simulation.")
        return "MOCK ONLY: fixture identity checked, no RTL simulation\nMOCK_FIXTURE_OK\n", 1
    logs = []
    for name in ("baseline", "candidate"):
        logs.append(f"[iverilog + vvp] {name}\n")
        try:
            logs.append(simulate(files[name], files["testbench"], out / f"{name}.vvp"))
        except RuntimeError as error:
            raise RuntimeError("".join(logs) + str(error)) from error
    return "".join(logs), 152


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("baseline-dir", "worktree", "artifacts"):
        parser.add_argument("--" + key, type=Path, required=True)
    for key in ("action-id", "baseline", "candidate", "flow-id"):
        parser.add_argument("--" + key, required=True)
    parser.add_argument("--mock", action="store_true")
    args = parser.parse_args()
    out = args.artifacts / "verification"
    out.mkdir(parents=True, exist_ok=True)
    log = out / "sim.log"
    try:
        text, count = verify(args.baseline_dir, args.worktree, out, args.mock)
    except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as error:
        log.write_text(str(error), encoding="utf-8")
        print(error, file=sys.stderr)
        return 1
    log.write_text(text, encoding="utf-8")
    record = dict(action_id=args.action_id, baseline=args.baseline, candidate=args.candidate,
                  flow_id=args.flow_id, exit_code=0, mock=args.mock,
                  backend="fixture" if args.mock else "iverilog",
                  cases=dict(planned=count, passed=count, failed=0, skipped=0),
                  log="verification/sim.log", log_sha256=hashlib.sha256(log.read_bytes()).hexdigest())
    (out / "verify.json").write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
