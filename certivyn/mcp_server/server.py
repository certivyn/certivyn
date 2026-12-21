"""Certivyn's Measurement Gate over MCP.

Every tool only computes: it reads its inputs, calls Concordyn locally, and returns a decision. Nothing is
stored, sent or changed, so every tool is labelled read-only, idempotent and closed-world. Logging decisions
is the caller's job (the command line has --log).
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Literal, Optional

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError

from certivyn import __version__
from certivyn.gate import gate_benchmark, gate_release, gate_run, gate_runs
from certivyn.policies import PolicyError, list_example_policies, load_policy, policy_sha256, validate_policy
from certivyn.reporting import explain_decision as _explain
from certivyn.review import record_review as _record_review
from certivyn.schemas.decision import GateDecision, ReviewRecord

INSTRUCTIONS = (
    "Certivyn's Measurement Gate decides whether a clinical AI agent's output may be finalized (allow), "
    "should go back to the agent (refine) or must go to a person (human_review), with a recorded reason for each. "
    "gate_run judges one live run from Concordyn's checks (no gold label needed); gate_release judges an agent "
    "version from a Concordyn benchmark report. Policies hold every threshold: give a policy inline, or the name "
    "of one from list_policies. The gate fails closed: anything it cannot judge goes to human review. "
    "Synthetic data only. Not for clinical use."
)


def _annotations(title: str) -> dict[str, Any]:
    return {"title": title, "readOnlyHint": True, "destructiveHint": False,
            "idempotentHint": True, "openWorldHint": False}


def _policy_dir() -> Optional[Path]:
    env = os.environ.get("CERTIVYN_POLICY_DIR")
    return Path(env) if env else None


def _named_policies() -> dict[str, Path]:
    paths = list(list_example_policies())
    if _policy_dir() and _policy_dir().is_dir():
        paths += sorted(_policy_dir().glob("*.yaml"))
    out: dict[str, Path] = {}
    for p in paths:
        try:
            out[load_policy(p).policy_id] = p
        except PolicyError:
            continue
    return out


def _resolve(policy: Any) -> Any:
    try:
        if isinstance(policy, str):
            named = _named_policies()
            if policy not in named:
                raise ToolError(f"no policy named {policy!r}; available: {', '.join(sorted(named)) or 'none'}")
            return load_policy(named[policy])
        return load_policy(policy)
    except PolicyError as exc:
        problems = "; ".join(f"{p.field}: {p.message}" for p in exc.check.problems)
        raise ToolError(f"{exc}. All problems: {problems}") from exc


def build_server() -> FastMCP:
    mcp = FastMCP("certivyn", instructions=INSTRUCTIONS, version=__version__)

    @mcp.tool(annotations=_annotations("List gate policies"))
    def list_policies() -> list[dict[str, Any]]:
        """Policies available by name: the bundled examples, plus any in CERTIVYN_POLICY_DIR."""
        out = []
        for pid, path in sorted(_named_policies().items()):
            pol = load_policy(path)
            out.append({"policy_id": pid, "version": pol.version, "description": pol.description,
                        "gates": [n for n in ("run_gate", "release_gate") if getattr(pol, n) is not None],
                        "policy_sha256": policy_sha256(pol)})
        return out

    @mcp.tool(name="validate_policy", annotations=_annotations("Check a policy"))
    def validate_policy_tool(policy: dict[str, Any]) -> dict[str, Any]:
        """Check a policy and list every problem, before using it."""
        return validate_policy(policy).as_dict()

    @mcp.tool(name="gate_run", annotations=_annotations("Gate one live run"))
    def gate_run_tool(run: dict[str, Any], policy: dict[str, Any] | str,
                      sources: Optional[dict[str, str]] = None, attempt: int = 1) -> GateDecision:
        """Decide one live agent run: allow, refine or human_review, with reasons. `run` is a Concordyn run
        (record_id, trajectory, final_output?, citation_spans?, required_before?, expected_facts?). `attempt`
        is 1 for the first try. Bad input goes to human_review; it never raises for a bad run."""
        return gate_run(run, _resolve(policy), sources=sources, attempt=attempt)

    @mcp.tool(name="gate_runs", annotations=_annotations("Gate many live runs"))
    def gate_runs_tool(runs: list[dict[str, Any]], policy: dict[str, Any] | str,
                       sources: Optional[dict[str, str]] = None,
                       attempts: Optional[dict[str, int]] = None) -> list[GateDecision]:
        """Decide many live runs, one decision each, in input order. `attempts` maps record_id to attempt."""
        return gate_runs(runs, _resolve(policy), sources=sources, attempts=attempts)

    @mcp.tool(name="gate_release", annotations=_annotations("Gate an agent version"))
    def gate_release_tool(policy: dict[str, Any] | str, report: Optional[dict[str, Any]] = None,
                          pack_id: Optional[str] = None, run_id: Optional[str] = None,
                          subject_id: Optional[str] = None) -> GateDecision:
        """Decide whether an agent version may be released: give a Concordyn benchmark report, or a reference
        pack_id and run_id to score first. Rates are judged by their 95% interval."""
        if (report is None) == (pack_id is None):
            raise ToolError("give either report, or pack_id and run_id")
        if report is not None:
            return gate_release(report, _resolve(policy), subject_id=subject_id)
        if not run_id:
            raise ToolError("pack_id needs run_id")
        return gate_benchmark(pack_id, run_id, _resolve(policy), subject_id=subject_id)

    @mcp.tool(name="record_review", annotations=_annotations("Record a person's review"))
    def record_review_tool(decision: dict[str, Any], outcome: Literal["allow", "refine", "reject"],
                           actor: str, reason: str) -> ReviewRecord:
        """Make the record of a named person's decision on a gate decision (sent to review, or overridden).
        Returns the record; storing it is the caller's job."""
        try:
            return _record_review(decision, outcome, actor, reason)
        except ValueError as exc:
            raise ToolError(str(exc)) from exc

    @mcp.tool(name="explain_decision", annotations=_annotations("Explain a decision"))
    def explain_decision_tool(decision: dict[str, Any]) -> str:
        """A gate decision in plain words, as Markdown."""
        return _explain(decision)

    return mcp


def main() -> None:
    build_server().run(transport=os.environ.get("MCP_TRANSPORT", "stdio"))
