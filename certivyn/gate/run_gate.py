"""Run gate: may this one live output be finalized?

Concordyn's check_runs measures the run (no gold label needed); the policy maps each issue code to an
outcome. The run gate checks process, not correctness: a run can pass every check and still be wrong,
which is why the release gate exists.
"""

from __future__ import annotations

from typing import Any, Optional, Union

import concordyn
from concordyn import check_runs
from concordyn.engine.validation import ConcordynInputError

import certivyn
from certivyn.gate.common import run_outcome, sha256_json
from certivyn.gate.contract import ContractReader, MissingField
from certivyn.policies import load_policy, policy_sha256
from certivyn.schemas.decision import GateDecision, GateReason
from certivyn.schemas.policy import GatePolicy

ISSUE_DETAIL = {
    "no_decision": "The run never reached a decision. Ask the agent to finish.",
    "missing_check": "It decided or wrote before a required check. Ask the agent to run the check first.",
    "step_error": "A step failed. Ask the agent to retry the step.",
    "quote_not_found": "It quoted text that is not in the source. Ask for a real quote.",
    "quote_offset_mismatch": "A real quote was given the wrong position. Ask for the correct position.",
    "fact_not_stated": "A value it was given never appears in its steps. Ask it to use the value.",
    "fact_mismatch": "At the decision it held a wrong value (patient, protocol or result). A person should check.",
    "fact_changed": "It had a value right, then replaced it with a wrong one. A person should check.",
    "decided_after_error": "It decided after a step had failed. A person should check.",
    "quote_unverifiable": "It quoted a source the gate was not given, so the quote cannot be checked.",
}


def _observed(code: str, run: dict[str, Any], reader: ContractReader, expected: dict[str, Any]) -> str:
    """Plain-language evidence for one issue code, from contract fields only."""
    t = "runs[]."
    if code == "missing_check":
        parts = []
        for step in reader.get(run, "checks_before_acting.steps", t + "checks_before_acting.steps[].step_id") or []:
            missing = reader.get(step, "missing", t + "checks_before_acting.steps[].missing[]")
            if missing:
                sid = reader.get(step, "step_id", t + "checks_before_acting.steps[].step_id")
                parts.append(f"step {sid} came before {', '.join(missing)}")
        return "; ".join(parts) or "a required check was missing"
    if code in ("fact_mismatch", "fact_not_stated", "fact_changed"):
        parts = []
        for fact in reader.get(run, "facts", t + "facts[].fact") or []:
            name = reader.get(fact, "fact", t + "facts[].fact")
            status = reader.get(fact, "status", t + "facts[].status")
            changed = reader.get(fact, "changed_after_match", t + "facts[].changed_after_match")
            at = reader.get(fact, "at_decision", t + "facts[].at_decision")
            if (code == "fact_mismatch" and status == "mismatch") or (code == "fact_not_stated" and status == "not_stated") \
                    or (code == "fact_changed" and changed):
                given = expected.get(name)
                parts.append(f"{name}: {at!r} at the decision, given {given!r}" if status != "not_stated"
                             else f"{name}: never stated (given {given!r})")
        return "; ".join(parts) or code
    if code in ("quote_not_found", "quote_offset_mismatch", "quote_unverifiable"):
        status = {"quote_not_found": "not_found", "quote_offset_mismatch": "offset_mismatch",
                  "quote_unverifiable": "unverifiable"}[code]
        wheres = [reader.get(q, "where", t + "quotes[].where")
                  for q in reader.get(run, "quotes", t + "quotes[].status") or []
                  if reader.get(q, "status", t + "quotes[].status") == status]
        return f"{len(wheres)} quote(s): " + ", ".join(wheres) if wheres else code
    if code in ("step_error", "decided_after_error"):
        failed = reader.get(run, "failed_steps", t + "failed_steps[]") or []
        return "failed step(s): " + ", ".join(failed) if failed else code
    if code == "no_decision":
        return "no decide step and no final answer label"
    return code


def _decision(*, subject: str, attempt: int, reasons: list[GateReason], policy: GatePolicy, policy_hash: str,
              input_sha: str, settings_sha: Optional[str], concordyn_version: str) -> GateDecision:
    return GateDecision(
        decision_id=sha256_json({"kind": "run", "subject": subject, "attempt": attempt, "policy": policy_hash,
                                 "input": input_sha, "settings": settings_sha}),
        kind="run", subject_id=subject, attempt=attempt, outcome=run_outcome(reasons), reasons=reasons,
        policy_id=policy.policy_id, policy_version=policy.version, policy_sha256=policy_hash,
        input_sha256=input_sha, settings_sha256=settings_sha, concordyn_version=concordyn_version,
        certivyn_version=certivyn.__version__)


def _fail_closed(run: Any, policy: GatePolicy, policy_hash: str, attempt: int, rule: str, observed: str,
                 detail: str) -> GateDecision:
    subject = str(run.get("record_id")) if isinstance(run, dict) and run.get("record_id") else "(no record_id)"
    reason = GateReason(rule=rule, observed=observed[:2000], outcome="human_review", detail=detail)
    return _decision(subject=subject, attempt=attempt, reasons=[reason], policy=policy, policy_hash=policy_hash,
                     input_sha=sha256_json(run), settings_sha=None, concordyn_version=concordyn.__version__)


def gate_run(run: dict[str, Any], policy: Union[GatePolicy, dict, str], *,
             sources: Optional[dict[str, str]] = None, attempt: int = 1) -> GateDecision:
    """Decide one live run. `run` is a Concordyn run (record_id, trajectory, final_output?, citation_spans?,
    required_before?, expected_facts?). `attempt` is 1 for the first try, 2 after one refinement, and so on.
    Never raises on a bad run: anything the gate cannot judge goes to human review."""
    policy = load_policy(policy)
    if policy.run_gate is None:
        raise ValueError(f"policy {policy.policy_id!r} has no run_gate")
    if attempt < 1:
        raise ValueError("attempt starts at 1")
    rules = policy.run_gate
    policy_hash = policy_sha256(policy)
    try:
        report = check_runs([run], settings=rules.check_settings or None, sources=sources).model_dump(mode="json")
    except ConcordynInputError as exc:
        return _fail_closed(run, policy, policy_hash, attempt, "input:invalid", str(exc),
                            "Concordyn could not read this run, so the gate cannot judge it.")
    except Exception as exc:  # noqa: BLE001 - any failure to measure must fail closed
        return _fail_closed(run, policy, policy_hash, attempt, "input:error", f"{type(exc).__name__}: {exc}",
                            "Concordyn failed while measuring this run, so the gate cannot judge it.")

    reader = ContractReader()
    try:
        runs = reader.get(report, "runs", "runs[].record_id")
        if not isinstance(runs, list) or len(runs) != 1:
            raise MissingField("runs[].record_id", "expected exactly one run")
        one = runs[0]
        subject = str(reader.get(one, "record_id", "runs[].record_id"))
        issues = list(reader.get(one, "issues", "runs[].issues[]"))
        decision = reader.get(one, "decision", "runs[].decision", required=False)
        input_sha = reader.get(report, "input_sha256", "input_sha256")
        settings_sha = reader.get(report, "settings_sha256", "settings_sha256")
        version = reader.get(report, "concordyn_version", "concordyn_version")
        expected = run.get("expected_facts") or {}
        reasons: list[GateReason] = []
        for code in issues:
            listed = code in rules.issue_outcomes
            outcome = rules.issue_outcomes[code] if listed else rules.unlisted_issue
            detail = ISSUE_DETAIL.get(code, "Concordyn reported an issue this version of Certivyn does not know.")
            if not listed:
                detail += " The policy does not list this code, so it gets the policy's unlisted_issue outcome."
            reasons.append(GateReason(rule=f"issue:{code}", observed=_observed(code, one, reader, expected),
                                      outcome=outcome, detail=detail))
        if decision is not None and decision in rules.always_review_labels:
            reasons.append(GateReason(rule="label:always_review", observed=f"decision {decision!r}",
                                      outcome="human_review",
                                      detail="The policy sends every decision with this label to a person."))
        if not reasons:
            reasons.append(GateReason(rule="issues:none", observed="no issues", outcome="allow",
                                      detail="Every check Concordyn ran on this run passed."))
        if run_outcome(reasons) == "refine" and attempt > rules.max_refinements:
            reasons.append(GateReason(
                rule="refinements:limit", observed=f"attempt {attempt} after {attempt - 1} refinement(s)",
                threshold=f"at most {rules.max_refinements} refinement(s)", outcome="human_review",
                detail="The agent has used its refinements and still has issues, so a person decides."))
    except MissingField as exc:
        return _fail_closed(run, policy, policy_hash, attempt, "contract:missing_field", str(exc),
                            "Concordyn's result lacked a field the gate relies on, so the gate cannot judge it.")
    return _decision(subject=subject, attempt=attempt, reasons=reasons, policy=policy, policy_hash=policy_hash,
                     input_sha=input_sha, settings_sha=settings_sha, concordyn_version=version)


def gate_runs(runs: list[dict[str, Any]], policy: Union[GatePolicy, dict, str], *,
              sources: Optional[dict[str, str]] = None,
              attempts: Optional[dict[str, int]] = None) -> list[GateDecision]:
    """Decide many runs, one decision each, in input order. Each run is measured on its own, so each
    decision carries that run's own fingerprint. `attempts` maps record_id to its attempt number."""
    policy = load_policy(policy)
    attempts = attempts or {}
    return [gate_run(r, policy, sources=sources,
                     attempt=attempts.get(str(r.get("record_id")), 1) if isinstance(r, dict) else 1)
            for r in runs]
