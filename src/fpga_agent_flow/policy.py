"""Workflow profiles, Vivado utilization parsing and pluggable acceptance policies."""

from decimal import Decimal
from pathlib import Path
import re

from . import timing

WORKFLOWS = ("sim", "synth", "route")
ACCEPTANCE_KINDS = ("timing", "verification", "signoff", "utilization")
RESOURCES = ("luts", "ffs", "bram", "dsp")

PIPELINE_NEXT = {
    "sim": {"plan": "review", "candidate": "impl", "impl": "tb", "tb": "verify"},
    "synth": {
        "plan": "review", "candidate": "impl", "impl": "tb",
        "tb": "verify", "verify": "approval", "approval": "synth",
    },
    "route": {
        "plan": "review", "candidate": "impl", "impl": "tb",
        "tb": "verify", "verify": "approval", "approval": "synth", "synth": "route",
    },
}

BUILD_STAGES = {
    "sim": (),
    "synth": ("synth",),
    "route": ("synth", "route"),
}

FINAL_BUILD_STAGE = {
    "sim": None,
    "synth": "synth",
    "route": "route",
}

RESOURCE_LABELS = {
    "slice luts": "luts",
    "slice luts*": "luts",
    "clb luts": "luts",
    "clb luts*": "luts",
    "slice registers": "ffs",
    "clb registers": "ffs",
    "block ram tile": "bram",
    "dsps": "dsp",
}
NUMBER = re.compile(r"\d+(?:\.\d+)?")
PCT = re.compile(r"<?\d+(?:\.\d+)?")


def workflow_of(config):
    return config.get("workflow", "route")


def next_stage(config, stage):
    return PIPELINE_NEXT[workflow_of(config)][stage]


def build_stages(config):
    return BUILD_STAGES[workflow_of(config)]


def final_build_stage(config):
    return FINAL_BUILD_STAGE[workflow_of(config)]


def allowed_paths_for(config, stage):
    raw = config["allowed_paths"]
    if isinstance(raw, list):
        return raw if stage == "impl" else None
    return raw.get(stage)


def validate_relative_paths(values, label):
    if (not isinstance(values, list) or not values
            or any(not isinstance(value, str) or not value.strip() for value in values)
            or len(set(values)) != len(values)):
        raise ValueError(f"invalid {label}")
    for value in values:
        path_value = Path(value)
        if path_value.is_absolute() or ".." in path_value.parts or not path_value.parts:
            raise ValueError(f"{label} must use relative project paths")


def validate_allowed_paths(raw):
    if isinstance(raw, list):
        validate_relative_paths(raw, "allowed_paths")
        return
    if not isinstance(raw, dict) or not raw:
        raise ValueError("invalid allowed_paths")
    invalid = set(raw) - {"impl", "tb"}
    if invalid or "impl" not in raw:
        raise ValueError("allowed_paths mapping requires 'impl' and only allows 'impl' and 'tb'")
    for role, values in raw.items():
        validate_relative_paths(values, f"allowed_paths.{role}")


def _validate_decimal(value, name, *, allow_negative=False):
    number = Decimal(str(value))
    if not number.is_finite() or (not allow_negative and number < 0):
        raise ValueError(f"invalid {name}")
    return str(number)


def _validate_int(value, minimum, name):
    if type(value) is not int or value < minimum:
        raise ValueError(f"invalid {name}")
    return value


def _validate_ceilings(policy):
    for resource in RESOURCES:
        key = f"max_{resource}"
        if key in policy and policy[key] is not None:
            _validate_decimal(policy[key], key)


def normalize_acceptance(cfg):
    workflow = cfg.get("workflow", "route")
    if workflow not in WORKFLOWS:
        raise ValueError(f"unsupported workflow: {workflow}")

    raw = cfg.get("acceptance")
    if raw is None:
        if workflow == "sim":
            return {
                "kind": "verification",
                "min_cases": 1,
                "max_attempts": 3,
                "close_on_pass": False,
            }
        if "timing" not in cfg:
            raise ValueError("timing or acceptance policy is required")
        raw = {"kind": "timing", **cfg["timing"]}
    elif not isinstance(raw, dict):
        raise ValueError("acceptance must be an object")
    else:
        raw = dict(raw)
        if "kind" not in raw:
            raw["kind"] = "verification" if workflow == "sim" else "timing"

    kind = raw["kind"]
    if kind not in ACCEPTANCE_KINDS:
        raise ValueError(f"unsupported acceptance kind: {kind}")

    if workflow == "sim" and kind != "verification":
        raise ValueError("sim workflow requires acceptance kind 'verification'")
    if workflow != "sim" and kind == "verification":
        raise ValueError("verification acceptance requires workflow 'sim'")

    if kind == "timing":
        _validate_decimal(raw["min_gain_ns"], "min_gain_ns")
        if not isinstance(raw.get("target_clock"), str) or not raw["target_clock"].strip():
            raise ValueError("invalid timing policy")
        _validate_int(raw["max_attempts"], 1, "max_attempts")
        _validate_int(raw["max_unconstrained"], 0, "max_unconstrained")
        return raw

    if kind == "verification":
        raw.setdefault("min_cases", 1)
        raw.setdefault("max_attempts", 3)
        raw.setdefault("close_on_pass", False)
        _validate_int(raw["min_cases"], 1, "min_cases")
        _validate_int(raw["max_attempts"], 1, "max_attempts")
        if type(raw["close_on_pass"]) is not bool:
            raise ValueError("close_on_pass must be a boolean")
        return raw

    if kind == "signoff":
        raw.setdefault("max_attempts", 3)
        raw.setdefault("max_unconstrained", 0)
        raw.setdefault("require_hold_clean", True)
        raw.setdefault("allow_timing_regression", True)
        raw.setdefault("close_on_pass", True)
        _validate_int(raw["max_attempts"], 1, "max_attempts")
        _validate_int(raw["max_unconstrained"], 0, "max_unconstrained")
        for flag in ("require_hold_clean", "allow_timing_regression", "close_on_pass"):
            if type(raw[flag]) is not bool:
                raise ValueError(f"{flag} must be a boolean")
        if raw.get("min_wns_ns") is not None:
            _validate_decimal(raw["min_wns_ns"], "min_wns_ns", allow_negative=True)
        if raw.get("target_clock") is not None:
            if not isinstance(raw["target_clock"], str) or not raw["target_clock"].strip():
                raise ValueError("invalid target_clock")
        _validate_ceilings(raw)
        return raw

    # kind == "utilization"
    raw.setdefault("max_attempts", 3)
    raw.setdefault("max_unconstrained", 0)
    raw.setdefault("check_timing", True)
    raw.setdefault("allow_timing_regression", False)
    raw.setdefault("allow_other_regression", True)
    _validate_int(raw["max_attempts"], 1, "max_attempts")
    _validate_int(raw["max_unconstrained"], 0, "max_unconstrained")
    for flag in ("check_timing", "allow_timing_regression", "allow_other_regression"):
        if type(raw[flag]) is not bool:
            raise ValueError(f"{flag} must be a boolean")
    target = raw.get("target_resource", "luts")
    if target not in RESOURCES:
        raise ValueError(f"unsupported target_resource: {target}")
    raw["target_resource"] = target
    if raw.get("min_reduction") is not None:
        _validate_decimal(raw["min_reduction"], "min_reduction")
    if raw.get("min_reduction_pct") is not None:
        _validate_decimal(raw["min_reduction_pct"], "min_reduction_pct")
    if raw.get("target_max") is not None:
        _validate_decimal(raw["target_max"], "target_max")
    if raw.get("min_wns_ns") is not None:
        _validate_decimal(raw["min_wns_ns"], "min_wns_ns", allow_negative=True)
    _validate_ceilings(raw)
    if (raw.get("min_reduction") is None and raw.get("min_reduction_pct") is None
            and raw.get("target_max") is None
            and not any(raw.get(f"max_{r}") is not None for r in RESOURCES)):
        raise ValueError("utilization acceptance requires at least one reduction or ceiling target")
    return raw


def requires_baseline_timing(policy):
    kind = policy["kind"]
    if kind == "timing":
        return True
    if kind == "signoff":
        return not policy["allow_timing_regression"]
    if kind == "utilization":
        return policy["check_timing"] and not policy["allow_timing_regression"]
    return False


def requires_baseline_utilization(policy):
    kind = policy["kind"]
    if kind != "utilization":
        return False
    return (
        policy.get("min_reduction") is not None
        or policy.get("min_reduction_pct") is not None
        or not policy["allow_other_regression"]
    )


def needs_utilization_report(policy):
    if policy["kind"] == "utilization":
        return True
    return any(policy.get(f"max_{r}") is not None for r in RESOURCES)


def parse_utilization(path):
    """Parse key resource rows from a Vivado `report_utilization` text file."""
    source = Path(path).read_text(encoding="utf-8", errors="replace")
    parsed = {}
    for line in source.splitlines():
        stripped = line.strip()
        if not stripped.startswith("|") or not stripped.endswith("|"):
            continue
        cells = [cell.strip() for cell in stripped[1:-1].split("|")]
        if len(cells) < 5:
            continue
        key = RESOURCE_LABELS.get(cells[0].lower())
        if not key or key in parsed:
            continue
        used, available, pct = cells[1], cells[-2], cells[-1]
        if not (NUMBER.fullmatch(used) and NUMBER.fullmatch(available) and PCT.fullmatch(pct)):
            continue
        parsed[key] = {
            "used": str(Decimal(used)),
            "available": str(Decimal(available)),
            "util_pct": pct,
        }
    if not parsed:
        raise ValueError("no recognized Vivado utilization rows found")
    return parsed


def _check_ceilings(utilization, policy):
    for resource in RESOURCES:
        limit = policy.get(f"max_{resource}")
        if limit is None:
            continue
        if not utilization or resource not in utilization:
            return f"missing utilization metric for {resource}"
        if Decimal(utilization[resource]["used"]) > Decimal(str(limit)):
            return f"{resource} usage {utilization[resource]['used']} exceeds max_{resource} ({limit})"
    return None


def _check_timing_guardrails(base_metrics, result_metrics, policy):
    if result_metrics["unconstrained"] is None:
        raise ValueError("Vivado check_timing coverage is missing")
    require_hold = policy.get("require_hold_clean", True)
    if (not result_metrics["covered"]
            or result_metrics["unconstrained"] > policy["max_unconstrained"]
            or (require_hold and (
                Decimal(result_metrics["whs"]) < 0
                or Decimal(result_metrics["wpws"]) < 0
                or result_metrics["hold_failures"]
                or result_metrics["pulse_failures"]
            ))):
        return "hold, pulse width or constraint coverage failed"
    clock = policy.get("target_clock")
    if clock:
        after = result_metrics["clocks"].get(clock)
        if not after or not after["total"]:
            raise ValueError(f"missing measured setup endpoints for {clock}")
    if policy.get("min_wns_ns") is not None:
        min_wns = Decimal(str(policy["min_wns_ns"]))
        if Decimal(result_metrics["wns"]) < min_wns:
            return f"global WNS {result_metrics['wns']} below min_wns_ns ({min_wns})"
        if clock and Decimal(result_metrics["clocks"][clock]["wns"]) < min_wns:
            return f"target clock {clock} WNS below min_wns_ns ({min_wns})"
    if not policy.get("allow_timing_regression", True):
        if not base_metrics:
            raise ValueError("baseline timing metrics required to check timing regression")
        if (Decimal(result_metrics["wns"]) < Decimal(base_metrics["wns"])
                or Decimal(result_metrics["tns"]) < Decimal(base_metrics["tns"])):
            return "global timing regressed"
        if clock:
            before = base_metrics["clocks"].get(clock)
            after = result_metrics["clocks"].get(clock)
            if not before or not before["total"]:
                raise ValueError(f"missing baseline setup endpoints for {clock}")
            if (Decimal(after["wns"]) < Decimal(before["wns"])
                    or Decimal(after["tns"]) < Decimal(before["tns"])
                    or after["failures"] > before["failures"]):
                return "target clock timing regressed"
    return None


def assess_verification(proof, policy):
    cases = proof["cases"]
    if cases["passed"] < policy.get("min_cases", 1):
        return "miss", f"passed cases ({cases['passed']}) below min_cases ({policy.get('min_cases', 1)})"
    verdict = "closed" if policy.get("close_on_pass", False) else "accepted"
    return verdict, f"verification passed ({cases['passed']}/{cases['planned']} cases)"


def assess_build(base_metrics, base_util, result_metrics, result_util, policy):
    kind = policy["kind"]
    if kind == "timing":
        return timing.assess(base_metrics, result_metrics, policy)

    if kind == "signoff":
        timing_err = _check_timing_guardrails(base_metrics, result_metrics, policy)
        if timing_err:
            return "miss", timing_err
        util_err = _check_ceilings(result_util, policy)
        if util_err:
            return "miss", util_err
        verdict = "closed" if policy.get("close_on_pass", True) else "accepted"
        return verdict, "configured build signoff checks passed"

    if kind == "utilization":
        if policy.get("check_timing", True):
            timing_err = _check_timing_guardrails(base_metrics, result_metrics, policy)
            if timing_err:
                return "miss", timing_err
        util_err = _check_ceilings(result_util, policy)
        if util_err:
            return "miss", util_err
        target = policy.get("target_resource", "luts")
        if not result_util or target not in result_util:
            raise ValueError(f"missing utilization metric for target_resource '{target}'")
        after_used = Decimal(result_util[target]["used"])

        if not policy.get("allow_other_regression", True):
            if not base_util:
                raise ValueError("baseline utilization required to check resource regression")
            for resource in RESOURCES:
                if resource == target or resource not in base_util or resource not in result_util:
                    continue
                if Decimal(result_util[resource]["used"]) > Decimal(base_util[resource]["used"]):
                    return "miss", f"{resource} usage regressed"

        if policy.get("min_reduction") is not None or policy.get("min_reduction_pct") is not None:
            if not base_util or target not in base_util:
                raise ValueError(f"baseline utilization required for target_resource '{target}'")
            before_used = Decimal(base_util[target]["used"])
            delta = before_used - after_used
            if policy.get("min_reduction") is not None and delta < Decimal(str(policy["min_reduction"])):
                return "miss", f"{target} reduction ({delta}) below min_reduction ({policy['min_reduction']})"
            if policy.get("min_reduction_pct") is not None:
                if before_used <= 0:
                    return "miss", f"baseline {target} usage is zero; cannot compute percentage reduction"
                pct = (delta / before_used) * Decimal("100")
                if pct < Decimal(str(policy["min_reduction_pct"])):
                    return "miss", f"{target} reduction ({pct:.2f}%) below min_reduction_pct ({policy['min_reduction_pct']}%)"

        if policy.get("target_max") is not None and after_used <= Decimal(str(policy["target_max"])):
            return "closed", f"{target} usage ({after_used}) met target_max ({policy['target_max']})"
        if (policy.get("min_reduction") is None and policy.get("min_reduction_pct") is None
                and policy.get("target_max") is None):
            return "closed", "configured utilization ceilings passed"
        return "accepted", f"{target} utilization improved within configured limits"

    raise ValueError(f"unsupported build acceptance kind: {kind}")
