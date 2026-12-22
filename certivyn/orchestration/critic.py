"""Critics explain a gate decision to the agent. The built-in one follows rules: it uses Concordyn's findings,
calls no model, and gives the same report every time. Any object with `name` and `critique` can replace it."""

from __future__ import annotations

from typing import Any, Optional, Protocol, Union

from concordyn import check_runs

from certivyn.gate import gate_run
from certivyn.gate.contract import ContractReader, MissingField
from certivyn.policies import load_policy
from certivyn.schemas.attribution import AttributionFinding, AttributionReport
from certivyn.schemas.decision import GateDecision
from certivyn.schemas.policy import GatePolicy

FIXES = {
    "no_decision": "Finish the task and end with one clear decision.",
    "step_error": "Run the failed step again, and use its result only if it succeeds.",
    "decided_after_error": "Run the failed step again before you decide. Do not decide on a failed step.",
    "quote_not_found": "Quote the source word for word, or remove the quote.",
    "quote_offset_mismatch": "Keep the quote, and correct its start and end positions in the source.",
    "quote_unverifiable": "Quote only from the sources you were given.",
    "fact_mismatch": "Read this value again from the record, and decide with the value you were given.",
    "fact_changed": "This value was right earlier and was then replaced. Find where it changed, and keep the right one.",
    "fact_not_stated": "State the value you used for this fact in the step where you decide.",
}
_QUOTES = {"quote_not_found": "not_found", "quote_offset_mismatch": "offset_mismatch",
           "quote_unverifiable": "unverifiable"}


class Critic(Protocol):
    name: str

    def critique(self, run: dict[str, Any], decision: GateDecision, *, policy: GatePolicy,
                 sources: Optional[dict[str, str]] = None) -> AttributionReport:
        """Explain the decision. The Supervisor refuses a report that points to steps the run does not have."""


def _steps(run: dict[str, Any]) -> list[dict[str, Any]]:
    steps = run.get("trajectory")
    return [s for s in steps if isinstance(s, dict)] if isinstance(steps, list) else []


class RuleCritic:
    name = "certivyn-rules"

    def critique(self, run: dict[str, Any], decision: GateDecision, *, policy: GatePolicy,
                 sources: Optional[dict[str, str]] = None) -> AttributionReport:
        measured = self._measure(run, policy, sources)
        findings = []
        for reason in decision.reasons:
            if reason.outcome == "allow" or not reason.rule.startswith("issue:"):
                continue  # limits and labels are for the person, not something the agent can fix
            code = reason.rule.removeprefix("issue:")
            steps, fix = self._evidence(code, run, measured)
            findings.append(AttributionFinding(
                category=code, evidence_step_ids=steps, observed=reason.observed, suggested_fix=fix,
                severity="fixable" if reason.outcome == "refine" else "needs_person"))
        return AttributionReport(decision_id=decision.decision_id, record_id=decision.subject_id, critic=self.name,
                                 findings=findings)

    @staticmethod
    def _measure(run: dict[str, Any], policy: GatePolicy, sources: Optional[dict[str, str]]) -> dict[str, Any]:
        settings = policy.run_gate.check_settings if policy.run_gate else None
        try:
            report = check_runs([run], settings=settings or None, sources=sources).model_dump(mode="json")
            return ContractReader().get(report, "runs", "runs[].record_id")[0]
        except Exception:  # noqa: BLE001 - the gate has already failed closed; the critic just has less to point to
            return {}

    @staticmethod
    def _evidence(code: str, run: dict[str, Any], one: dict[str, Any]) -> tuple[list[str], str]:
        reader, known = ContractReader(), {str(s.get("step_id")) for s in _steps(run)}
        steps: list[str] = []
        fix = FIXES.get(code, "Look at what was found, correct it, and decide again.")
        try:
            if code == "missing_check":
                needed = []
                for s in reader.get(one, "checks_before_acting.steps", "runs[].checks_before_acting.steps[].step_id"):
                    missing = reader.get(s, "missing", "runs[].checks_before_acting.steps[].missing[]")
                    if missing:
                        sid = reader.get(s, "step_id", "runs[].checks_before_acting.steps[].step_id")
                        steps.append(sid)
                        needed.append(f"Before step {sid}, complete: {', '.join(missing)}.")
                fix = " ".join(["Do the required checks first.", *needed])
            elif code in ("step_error", "decided_after_error"):
                steps = list(reader.get(one, "failed_steps", "runs[].failed_steps[]"))
            elif code in _QUOTES:
                steps = [reader.get(q, "where", "runs[].quotes[].where")
                         for q in reader.get(one, "quotes", "runs[].quotes[].status")
                         if reader.get(q, "status", "runs[].quotes[].status") == _QUOTES[code]]
            elif code in ("fact_mismatch", "fact_changed"):
                for f in reader.get(one, "facts", "runs[].facts[].fact"):
                    wrong = reader.get(f, "status", "runs[].facts[].status") == "mismatch" if code == "fact_mismatch" \
                        else reader.get(f, "changed_after_match", "runs[].facts[].changed_after_match")
                    if wrong:
                        name = reader.get(f, "fact", "runs[].facts[].fact")
                        value = reader.get(f, "at_decision", "runs[].facts[].at_decision")
                        steps += [str(s.get("step_id")) for s in _steps(run)
                                  if (s.get("facts") or {}).get(name, object()) == value][:1]
        except (MissingField, TypeError, AttributeError):
            pass
        return [s for s in dict.fromkeys(steps) if s in known], fix


def critique_run(run: dict[str, Any], policy: Union[GatePolicy, dict, str], *,
                 sources: Optional[dict[str, str]] = None, attempt: int = 1) -> AttributionReport:
    """Gate one run and explain the result with the built-in critic. No findings means there is nothing the critic can
    explain: the run was allowed, or the gate could not judge it. The gate decision says which."""
    policy = load_policy(policy)
    decision = gate_run(run, policy, sources=sources, attempt=attempt)
    return RuleCritic().critique(run, decision, policy=policy, sources=sources)
