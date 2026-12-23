"""Load and check gate policies. A bad policy is refused with every problem listed, before any run is gated."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Union

import yaml
from concordyn.schemas.checks import ISSUE_CODES
from pydantic import ValidationError

from certivyn.schemas.policy import GatePolicy

EXAMPLES_DIR = Path(__file__).resolve().parent / "examples"

# Warning codes listed in Concordyn's gate contract (docs/gate_contract.md, contract:warning_codes).
KNOWN_WARNING_CODES = (
    "no_gold", "missing_predictions", "multiple_comparisons", "small_subgroups",
    "calibration_not_informative", "no_confidence", "no_record_citations", "no_citations",
    "unverifiable_citations", "trajectory_not_scored", "trajectory_unscored_records",
    "decided_after_error", "unused_label", "absent_column", "unknown_source",
)


@dataclass(frozen=True)
class PolicyProblem:
    field: str
    message: str


@dataclass
class PolicyCheck:
    ok: bool
    problems: list[PolicyProblem] = field(default_factory=list)
    policy: GatePolicy | None = None

    def as_dict(self) -> dict[str, Any]:
        return {"ok": self.ok, "problems": [p.__dict__ for p in self.problems],
                "policy_id": self.policy.policy_id if self.policy else None,
                "policy_sha256": policy_sha256(self.policy) if self.policy else None}


class PolicyError(ValueError):
    """Raised when a policy cannot be used. `.check.problems` lists every problem."""

    def __init__(self, check: PolicyCheck):
        self.check = check
        first = check.problems[0] if check.problems else PolicyProblem("", "unknown problem")
        super().__init__(f"{len(check.problems)} policy problem(s); first: {first.field}: {first.message}")


def _read(source: Union[str, Path, dict[str, Any]]) -> Any:
    if isinstance(source, dict):
        return source
    path = Path(source)
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def validate_policy(source: Union[str, Path, dict[str, Any]]) -> PolicyCheck:
    """Check a policy (a dict, or a path to a YAML file) and list every problem found."""
    try:
        raw = _read(source)
    except (OSError, yaml.YAMLError) as exc:
        return PolicyCheck(False, [PolicyProblem("", f"cannot read the policy: {exc}")])
    if not isinstance(raw, dict):
        return PolicyCheck(False, [PolicyProblem("", "a policy must be a mapping of keys to values")])
    problems: list[PolicyProblem] = []
    try:
        policy = GatePolicy.model_validate(raw)
    except ValidationError as exc:
        for err in exc.errors():
            loc = ".".join(str(p) for p in err["loc"]) or "(policy)"
            problems.append(PolicyProblem(loc, err["msg"]))
        policy = None
    # Codes are checked even when other fields failed, so one pass lists everything.
    run_gate = raw.get("run_gate") if isinstance(raw.get("run_gate"), dict) else {}
    for code in (run_gate.get("issue_outcomes") or {}) if isinstance(run_gate.get("issue_outcomes"), dict) else {}:
        if code not in ISSUE_CODES:
            problems.append(PolicyProblem(f"run_gate.issue_outcomes.{code}",
                                          f"not a Concordyn issue code (known: {', '.join(ISSUE_CODES)})"))
    release = raw.get("release_gate") if isinstance(raw.get("release_gate"), dict) else {}
    warnings = release.get("review_on_warnings") or []
    for code in warnings if isinstance(warnings, list) else []:
        if code not in KNOWN_WARNING_CODES:
            problems.append(PolicyProblem("release_gate.review_on_warnings",
                                          f"{code!r} is not a Concordyn warning code"))
    problems.sort(key=lambda p: (p.field, p.message))
    if problems:
        return PolicyCheck(False, problems)
    return PolicyCheck(True, [], policy)


def load_policy(source: Union[str, Path, dict[str, Any], GatePolicy]) -> GatePolicy:
    """Return a checked policy, or raise PolicyError listing every problem."""
    if isinstance(source, GatePolicy):
        return source
    check = validate_policy(source)
    if not check.ok:
        raise PolicyError(check)
    assert check.policy is not None
    return check.policy


def policy_sha256(policy: GatePolicy) -> str:
    """Fingerprint of the policy's content (not its file layout or comments), with defaults filled in."""
    data = policy.model_dump(mode="json")
    release = policy.release_gate
    if release is not None:
        rules = data["release_gate"]
        if release.near_limit is None:
            rules.pop("near_limit")  # added in 0.2: without it, fingerprints match 0.1
        if release.max_subgroup_gap.items():
            rules.pop("unchecked_subgroups")  # added in 0.3.1: has no effect on a policy that checks subgroups
        else:
            # A policy that does not check them is judged differently since 0.3.1, so its fingerprint differs too.
            rules["unchecked_subgroups"] = release.unchecked_subgroups or "human_review"
    canonical = json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def list_example_policies() -> list[Path]:
    return sorted(EXAMPLES_DIR.glob("*.yaml"))


__all__ = [
    "EXAMPLES_DIR", "KNOWN_WARNING_CODES", "PolicyCheck", "PolicyError", "PolicyProblem",
    "list_example_policies", "load_policy", "policy_sha256", "validate_policy",
]
