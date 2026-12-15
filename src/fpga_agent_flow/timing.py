"""Parse Vivado timing summaries and apply project-configured criteria."""

from decimal import Decimal
import re
from pathlib import Path

STAGES = {"synth": "Synthesized", "route": "Routed"}
NUMBER = re.compile(r"[-+]?\d+(?:\.\d+)?")


def parse(path, stage):
    source = Path(path).read_text(encoding="utf-8", errors="replace")
    states = re.findall(r"(?m)^\|\s*Design State\s*:\s*(.+?)\s*$", source)
    if states != [STAGES[stage]]:
        raise ValueError(f"expected Vivado design state {STAGES[stage]}")
    if source.count("| Design Timing Summary") != 1:
        raise ValueError("expected one design timing summary")
    summary = source.split("| Design Timing Summary", 1)[1]
    match = re.search(r"(?m)^\s*WNS\(ns\)[^\n]*\n[ \t-]+\n([^\n]+)", summary)
    if match is None:
        raise ValueError("missing Vivado summary row")
    cols = match[1].split()
    if len(cols) != 12:
        raise ValueError("unexpected Vivado summary columns")
    for start in (0, 4, 8):
        if not all(NUMBER.fullmatch(v) for v in cols[start:start + 2]):
            raise ValueError("invalid slack column")
        if not all(v.isdecimal() for v in cols[start + 2:start + 4]):
            raise ValueError("invalid endpoint column")
        if int(cols[start + 2]) > int(cols[start + 3]):
            raise ValueError("failing endpoints exceed total endpoints")
    clocks = {}
    if "| Intra Clock Table" in source:
        table = source.split("| Intra Clock Table", 1)[1].split("| Inter Clock Table", 1)[0]
        for line in table.splitlines():
            fields = line.split()
            if len(fields) not in (9, 13):
                continue
            name, wns, tns, failures, total = fields[:5]
            if not (NUMBER.fullmatch(wns) and NUMBER.fullmatch(tns)
                    and failures.isdecimal() and total.isdecimal()):
                continue
            if name in clocks or int(failures) > int(total):
                raise ValueError(f"invalid or duplicate clock row: {name}")
            clocks[name] = dict(wns=wns, tns=tns, failures=int(failures), total=int(total))
    unconstrained = re.findall(r"checking unconstrained_internal_endpoints \((\d+)\)", source)
    return dict(
        wns=cols[0], tns=cols[1], failures=int(cols[2]), whs=cols[4], wpws=cols[8],
        hold_failures=int(cols[6]), pulse_failures=int(cols[10]),
        covered=all(int(cols[i]) > 0 for i in (3, 7, 11)),
        unconstrained=max(map(int, unconstrained), default=None), clocks=clocks,
    )


def assess(base, result, policy):
    clock = policy["target_clock"]
    before, after = base["clocks"].get(clock), result["clocks"].get(clock)
    if not before or not after or not before["total"] or not after["total"]:
        raise ValueError(f"missing measured setup endpoints for {clock}")
    if result["unconstrained"] is None:
        raise ValueError("Vivado check_timing coverage is missing")
    if (not result["covered"] or Decimal(result["whs"]) < 0 or Decimal(result["wpws"]) < 0
            or result["hold_failures"] or result["pulse_failures"]
            or result["unconstrained"] > policy["max_unconstrained"]):
        return "miss", "hold, pulse width or constraint coverage failed"
    if (Decimal(result["wns"]) < Decimal(base["wns"])
            or Decimal(result["tns"]) < Decimal(base["tns"])
            or Decimal(after["wns"]) < Decimal(before["wns"])
            or Decimal(after["tns"]) < Decimal(before["tns"])
            or after["failures"] > before["failures"]):
        return "miss", "global or target timing regressed"
    if (Decimal(result["wns"]) >= 0 and Decimal(result["tns"]) == 0 and result["failures"] == 0
            and Decimal(after["wns"]) >= 0 and Decimal(after["tns"]) == 0
            and after["failures"] == 0):
        return "closed", "configured routed checks passed"
    if Decimal(after["wns"]) - Decimal(before["wns"]) < Decimal(str(policy["min_gain_ns"])):
        return "miss", "target WNS gain below threshold"
    return "accepted", "target improved within configured limits"
