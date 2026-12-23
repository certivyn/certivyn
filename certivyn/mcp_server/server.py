"""Certivyn's Measurement Gate over MCP.

The gate tools only compute, and the history tools only read the run history named by CERTIVYN_STORE, so all are
labelled read-only, idempotent and closed-world.

With CERTIVYN_KEYS_FILE set, every call needs a valid API key, and three more tools can save to the history. They
make the decision themselves: a client can never save a decision it made up. Over HTTP the key comes in the
Authorization header; over stdio, in CERTIVYN_KEY. A history is never served over HTTP without keys.

With CERTIVYN_MEMORY set as well, five tools use the memory. An agent is not believed about anything that matters: the
server gates the run itself, under the one policy its owner chose (CERTIVYN_MEMORY_GATE), and looks up a person's approval in the run history.
"""

from __future__ import annotations

import os
from contextvars import ContextVar
from pathlib import Path
from typing import Any, Callable, Literal, Optional

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from fastmcp.server.dependencies import get_http_request
from fastmcp.server.middleware import Middleware

from certivyn import __version__
from certivyn.access import AccessError, Authenticator, KeyFile, Principal
from certivyn.gate import gate_benchmark, gate_release, gate_run, gate_runs
from certivyn.memory import MemoryStore, MemoryStoreError, load_memory_policy
from certivyn.orchestration.critic import critique_run
from certivyn.policies import PolicyError, list_example_policies, load_policy, policy_sha256, validate_policy
from certivyn.reporting import explain_decision as _explain
from certivyn.review import record_review as _record_review
from certivyn.schemas.attribution import AttributionReport
from certivyn.schemas.decision import GateDecision, ReviewRecord
from certivyn.schemas.history import AlertList, HistoryCheck, HistoryEntry, MetricTrend, RunComparison, RunList
from certivyn.schemas.memory import Forgotten, MemoryAudit, MemoryFact, NewFact, Provenance, Retrieval
from certivyn.storage import ResultStore, StoreError
from certivyn.storage import compare_runs as _compare
from certivyn.storage import get_metric_trend as _trend
from certivyn.storage import list_alerts as _alerts
from certivyn.storage import list_runs as _list

INSTRUCTIONS = (
    "Certivyn's Measurement Gate decides whether a clinical AI agent's output may be finalized (allow), "
    "should go back to the agent (refine) or must go to a person (human_review), with a recorded reason for each. "
    "gate_run judges one live run from Concordyn's checks (no gold label needed); gate_release judges an agent "
    "version from a Concordyn benchmark report. Policies hold every threshold: give a policy inline, or the name "
    "of one from list_policies. The gate fails closed: anything it cannot judge goes to human review. "
    "critique_run says what an agent should fix in a run that was sent back. "
    "If a memory is configured, store_fact keeps a fact with its exact quote and retrieve_facts returns one subject's facts. "
    "If a run history is configured, list_runs, compare_runs, get_metric_trend and verify_history read it. "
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


_caller: ContextVar[Optional[Principal]] = ContextVar("certivyn_caller", default=None)


class _RequireKey(Middleware):
    """No valid key, no tool: not even the list of them."""

    def __init__(self, authenticator: Authenticator, stdio_token: Optional[str]):
        self.authenticator = authenticator
        self.stdio_token = stdio_token

    def _identify(self) -> Principal:
        try:
            scheme, _, token = get_http_request().headers.get("authorization", "").partition(" ")
            token = token.strip() if scheme.lower() == "bearer" else ""
        except RuntimeError:  # not an HTTP request
            token = self.stdio_token or ""
        try:
            who = self.authenticator.authenticate(token) if token else None
        except Exception as exc:  # noqa: BLE001 - if the check itself fails, nobody gets in
            raise ToolError("access denied: keys cannot be checked right now") from exc
        if who is None:
            raise ToolError("access denied: a valid API key is required")
        return who

    async def _guarded(self, context: Any, call_next: Any) -> Any:
        mark = _caller.set(self._identify())
        try:
            return await call_next(context)
        finally:
            _caller.reset(mark)

    async def on_call_tool(self, context: Any, call_next: Any) -> Any:
        return await self._guarded(context, call_next)

    async def on_list_tools(self, context: Any, call_next: Any) -> Any:
        return await self._guarded(context, call_next)


def _allowed(permission: str) -> Optional[Principal]:
    who = _caller.get()
    if who is not None and permission not in who.permissions:
        raise ToolError(f"access denied: this key may not {permission.replace('memory-', 'use the memory to ')}")
    return who


def _tenant(who: Optional[Principal], asked: Optional[str]) -> Optional[str]:
    """A key limited to a tenant sees and saves only there, whatever it asks for."""
    if who is None or who.tenant_id is None:
        return asked
    if asked not in (None, who.tenant_id):
        raise ToolError("access denied: this key is for another tenant")
    return who.tenant_id


def _with_store(fn: Callable[[ResultStore], Any], *, read_only: bool) -> Any:
    path = os.environ.get("CERTIVYN_STORE")
    if not path:
        raise ToolError("no run history is configured: set CERTIVYN_STORE to the history file")
    try:
        with ResultStore(path, read_only=read_only) as store:
            return fn(store)
    except (StoreError, ValueError) as exc:
        raise ToolError(str(exc)) from exc


def _read_history(fn: Callable[[ResultStore, Optional[str]], Any], tenant_id: Optional[str] = None) -> Any:
    tenant = _tenant(_allowed("read"), tenant_id)
    return _with_store(lambda s: fn(s, tenant), read_only=True)


def _saving(title: str) -> dict[str, Any]:
    return {"title": title, "readOnlyHint": False, "destructiveHint": False,
            "idempotentHint": False, "openWorldHint": False}


def build_server(authenticator: Optional[Authenticator] = None, *, stdio_token: Optional[str] = None) -> FastMCP:
    """The server. With an `authenticator` (a KeyFile, or your own sign-on check) every call must carry a valid key,
    and the saving tools are added."""
    mcp = FastMCP("certivyn", instructions=INSTRUCTIONS, version=__version__)
    if authenticator is not None:
        mcp.add_middleware(_RequireKey(authenticator, stdio_token))
        _add_saving_tools(mcp)
        if os.environ.get("CERTIVYN_MEMORY"):
            _add_memory_tools(mcp)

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

    @mcp.tool(name="critique_run", annotations=_annotations("Say what to fix in one live run"))
    def critique_run_tool(run: dict[str, Any], policy: dict[str, Any] | str,
                          sources: Optional[dict[str, str]] = None, attempt: int = 1) -> AttributionReport:
        """Explain what went wrong in one live run: the kind of error, the steps that show it and what to try. Takes
        the same input as gate_run. Follows rules and calls no model. Advice only: gate_run decides."""
        return critique_run(run, _resolve(policy), sources=sources, attempt=attempt)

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

    @mcp.tool(name="list_runs", annotations=_annotations("List stored decisions"))
    def list_runs_tool(kind: Optional[Literal["run", "release"]] = None,
                       outcome: Optional[Literal["allow", "refine", "human_review"]] = None,
                       subject_id: Optional[str] = None, policy_id: Optional[str] = None,
                       project_id: Optional[str] = None, tenant_id: Optional[str] = None,
                       since: Optional[str] = None, until: Optional[str] = None, limit: int = 50) -> RunList:
        """Decisions in the run history, newest first, each with its latest review, and how many had each
        outcome. `since` (included) and `until` (not included) are dates or times with a zone."""
        return _read_history(lambda s, tenant: _list(
            s, kind=kind, outcome=outcome, subject_id=subject_id, policy_id=policy_id, project_id=project_id,
            tenant_id=tenant, since=since, until=until, limit=limit), tenant_id)

    @mcp.tool(name="compare_runs", annotations=_annotations("Compare two stored decisions"))
    def compare_runs_tool(first: int | str, second: int | str, project_id: Optional[str] = None,
                          tenant_id: Optional[str] = None) -> RunComparison:
        """What changed between two stored decisions: rules whose outcome differs, and each measure called better
        or worse only when the 95% intervals do not overlap. Name each by entry number, or by subject (its latest
        decision). Read `cautions` before drawing a conclusion."""
        return _read_history(lambda s, tenant: _compare(s, first, second, project_id=project_id, tenant_id=tenant),
                             tenant_id)

    @mcp.tool(name="get_metric_trend", annotations=_annotations("Follow one measure over time"))
    def get_metric_trend_tool(metric: str, subject_id: Optional[str] = None, policy_id: Optional[str] = None,
                              project_id: Optional[str] = None, tenant_id: Optional[str] = None) -> MetricTrend:
        """One measure (e.g. fnr, or gap.fnr.obesity_flag) across stored release decisions, oldest first.
        An unknown name returns the names this history has."""
        return _read_history(lambda s, tenant: _trend(s, metric, subject_id=subject_id, policy_id=policy_id,
                                                      project_id=project_id, tenant_id=tenant), tenant_id)

    @mcp.tool(name="list_alerts", annotations=_annotations("List early warnings"))
    def list_alerts_tool(kind: Optional[Literal["over_limit", "near_limit", "worse"]] = None,
                         metric: Optional[str] = None, project_id: Optional[str] = None,
                         tenant_id: Optional[str] = None, since: Optional[str] = None, until: Optional[str] = None,
                         limit: int = 50) -> AlertList:
        """Stored alerts, newest first: a measure past its policy limit, close to it, or clearly worse than the
        project's previous release decision. An alert is a warning; the decision stands on its own."""
        return _read_history(lambda s, tenant: _alerts(s, kind=kind, metric=metric, project_id=project_id,
                                                       tenant_id=tenant, since=since, until=until, limit=limit),
                             tenant_id)

    @mcp.tool(name="verify_history", annotations=_annotations("Check the history for tampering"))
    def verify_history_tool(expected_head: Optional[str] = None) -> HistoryCheck:
        """Walk the chain and name the first record that was changed or deleted. `expected_head` is a head copied
        earlier; without it, a history rewritten from end to end cannot be told from a real one."""
        return _read_history(lambda s, _: s.verify(expected_head))

    return mcp


def _add_saving_tools(mcp: FastMCP) -> None:
    @mcp.tool(name="save_run", annotations=_saving("Gate one live run and save the decision"))
    def save_run_tool(run: dict[str, Any], policy: dict[str, Any] | str, sources: Optional[dict[str, str]] = None,
                      attempt: int = 1, project_id: Optional[str] = None,
                      tenant_id: Optional[str] = None) -> HistoryEntry:
        """Decide one live run, as gate_run does, and save the decision to the history. The reasons can quote
        values from the run. Needs a key that may save."""
        who = _allowed("save")
        tenant = _tenant(who, tenant_id)
        decision = gate_run(run, _resolve(policy), sources=sources, attempt=attempt)
        return _with_store(lambda s: s.record_decision(decision, project_id=project_id, tenant_id=tenant,
                                                       recorded_by=who.label), read_only=False)

    @mcp.tool(name="save_release", annotations=_saving("Gate an agent version and save the decision"))
    def save_release_tool(report: dict[str, Any], policy: dict[str, Any] | str, subject_id: str,
                          project_id: Optional[str] = None, tenant_id: Optional[str] = None) -> HistoryEntry:
        """Decide whether an agent version may be released, as gate_release does, and save the decision, its
        summary numbers and any alerts. `subject_id` names the version. Needs a key that may save."""
        who = _allowed("save")
        tenant = _tenant(who, tenant_id)
        resolved = _resolve(policy)
        decision = gate_release(report, resolved, subject_id=subject_id)
        return _with_store(lambda s: s.record_decision(decision, report, policy=resolved, project_id=project_id,
                                                       tenant_id=tenant, recorded_by=who.label), read_only=False)

    @mcp.tool(name="save_review", annotations=_saving("Save a person's review"))
    def save_review_tool(decision_id: str, outcome: Literal["allow", "refine", "reject"],
                         reason: str) -> HistoryEntry:
        """Save a person's decision on a stored gate decision. The reviewer is the person the key was issued to, and
        cannot be given here. Needs a key that may review, which a key that may save never can."""
        who = _allowed("review")

        def save(store: ResultStore) -> HistoryEntry:
            about = [e for e in store.entries(tenant_id=who.tenant_id)
                     if e.decision and e.decision.decision_id == decision_id]
            if not about:
                raise StoreError("no such decision in this history")
            review = _record_review(about[-1].decision, outcome, who.actor, reason)
            return store.record_review(review, project_id=about[-1].project_id, tenant_id=about[-1].tenant_id,
                                       recorded_by=who.label)

        return _with_store(save, read_only=False)


def _with_memory(permission: str, tenant_id: Optional[str], fn: Callable[[MemoryStore, str], Any], *,
                 policy: bool = False) -> Any:
    who = _allowed(permission)
    if who is None:  # the tools are only added together with keys; this is a second lock
        raise ToolError("access denied: the memory needs an API key")
    tenant = _tenant(who, tenant_id)
    rules = os.environ.get("CERTIVYN_MEMORY_POLICY")
    if policy and not rules:
        raise ToolError("no memory policy is configured: set CERTIVYN_MEMORY_POLICY to a file that says how long facts are kept")
    try:
        with MemoryStore(os.environ["CERTIVYN_MEMORY"], rules if policy else None, tenant_id=tenant,
                         must_exist=not policy) as memory:
            return fn(memory, who.label)
    except (MemoryStoreError, StoreError, ValueError) as exc:
        raise ToolError(str(exc)) from exc


def _latest_review(decision: GateDecision, tenant_id: Optional[str]) -> Optional[ReviewRecord]:
    """The last thing a person decided about this decision, from the run history. Never from the caller."""
    path = os.environ.get("CERTIVYN_STORE")
    if not path or not Path(path).exists():
        return None
    with ResultStore(path, read_only=True) as store:
        if not store.verify().ok:
            raise StoreError("not saved: the run history has been changed, so approvals in it cannot be trusted")
        found = [e.review for e in store.entries() if e.tenant_id == tenant_id and e.review and e.review.decision_id == decision.decision_id]
    return found[-1] if found else None


def _add_memory_tools(mcp: FastMCP) -> None:
    @mcp.tool(name="store_fact", annotations=_saving("Remember a fact"))
    def store_fact_tool(fact: NewFact, run: dict[str, Any], sources: dict[str, str], attempt: int = 1,
                        tenant_id: Optional[str] = None) -> MemoryFact:
        """Remember one fact from one run. Every quote must be word for word in `sources`. The server gates the run itself,
        under a policy its owner chose. If the gate does not allow the run, a person must have approved that decision in the run
        history (save_run with the same policy and attempt, then save_review). The fact must be about the run's subject. If there is
        already a fact with this key, name it in `replaces`. Needs a key that may save facts."""
        def save(memory: MemoryStore, who: str) -> MemoryFact:
            chosen = os.environ.get("CERTIVYN_MEMORY_GATE")
            if not chosen:
                raise ToolError("no gate policy is chosen for the memory: set CERTIVYN_MEMORY_GATE to a name from list_policies")
            rules = _resolve(chosen)
            review = _latest_review(gate_run(run, rules, sources=sources, attempt=attempt), memory.tenant_id)
            return memory.save(fact, run=run, gate_policy=rules, sources=sources, attempt=attempt, review=review, recorded_by=who)

        return _with_memory("memory-save", tenant_id, save, policy=True)

    @mcp.tool(name="retrieve_facts", annotations=_saving("Read one subject's facts"))
    def retrieve_facts_tool(subject_id: str, reason: str, keys: Optional[list[str]] = None, limit: Optional[int] = None,
                            tenant_id: Optional[str] = None) -> Retrieval:
        """One subject's current facts, newest first, with their quotes. `reason` (at least 10 characters) says why you need
        them and is kept for good: leave patient details out of it. Ask only for the `keys` you need. Every read is logged,
        so this is not labelled read-only. Needs a key that may read the memory."""
        return _with_memory("memory-read", tenant_id, lambda m, who: m.retrieve(
            subject_id, reason=reason, actor=who, keys=keys, limit=limit), policy=True)

    @mcp.tool(name="get_provenance", annotations=_saving("Show where a fact came from"))
    def get_provenance_tool(fact_id: str, reason: str, tenant_id: Optional[str] = None) -> Provenance:
        """One fact and every fact it was built from, each with its quotes, run and gate decision. Logged like a read. Needs
        a key that may read the memory."""
        return _with_memory("memory-read", tenant_id, lambda m, who: m.provenance(fact_id, reason=reason, actor=who))

    @mcp.tool(name="forget", annotations={**_saving("Forget facts"), "destructiveHint": True})
    def forget_tool(reason: str, fact_id: Optional[str] = None, subject_id: Optional[str] = None,
                    tenant_id: Optional[str] = None) -> Forgotten:
        """Remove one fact and everything built from it, or all of one subject's facts. This cannot be undone. The log keeps
        who, when and why, never the fact. Needs a key that may forget, which a key that may save never can."""
        return _with_memory("memory-forget", tenant_id, lambda m, who: m.forget(
            fact_id, subject_id=subject_id, reason=reason, actor=who))

    @mcp.tool(name="audit_retrievals", annotations=_annotations("Who used the memory"))
    def audit_retrievals_tool(subject_id: Optional[str] = None, fact_id: Optional[str] = None, actor: Optional[str] = None,
                              kind: Optional[Literal["save", "read", "provenance", "forget", "purge"]] = None, limit: int = 50,
                              tenant_id: Optional[str] = None) -> MemoryAudit:
        """Who saved, read or removed facts, when and why, newest first, and whether the memory is intact. It never shows a
        fact. `actor` is as it appears in the entries. Needs a key that may read the history."""
        if not 1 <= limit <= 1000:
            raise ToolError("limit is from 1 to 1000")

        def audit(memory: MemoryStore, _: str) -> MemoryAudit:
            check = memory.verify()
            entries = memory.log(subject_id=subject_id, fact_id=fact_id, actor=actor, type=kind)
            return MemoryAudit(total=len(entries), entries=entries[:limit], intact=check.ok, problem=check.problem)

        return _with_memory("read", tenant_id, audit)


def main() -> None:
    transport = os.environ.get("MCP_TRANSPORT", "stdio")
    stdio = transport == "stdio"
    keys = os.environ.get("CERTIVYN_KEYS_FILE")
    authenticator = KeyFile(keys) if keys else None
    if authenticator is not None:
        try:
            authenticator.records()
        except AccessError as exc:
            raise SystemExit(f"certivyn-mcp: {exc}") from exc
    elif os.environ.get("CERTIVYN_MEMORY"):
        raise SystemExit("certivyn-mcp: a memory is not served without keys: set CERTIVYN_KEYS_FILE (make one with: certivyn "
                         "keys add --file keys.json --actor NAME --allow memory-read)")
    elif os.environ.get("CERTIVYN_STORE") and not stdio:
        raise SystemExit("certivyn-mcp: a history is not served over the network without keys: set "
                         "CERTIVYN_KEYS_FILE (make one with: certivyn keys add --file keys.json --actor NAME)")
    if os.environ.get("CERTIVYN_MEMORY"):  # a wrong setting should stop the server now, not an agent later
        try:
            if os.environ.get("CERTIVYN_MEMORY_POLICY"):
                load_memory_policy(os.environ["CERTIVYN_MEMORY_POLICY"])
            if os.environ.get("CERTIVYN_MEMORY_GATE"):
                _resolve(os.environ["CERTIVYN_MEMORY_GATE"])
        except (ValueError, ToolError) as exc:
            raise SystemExit(f"certivyn-mcp: {exc}") from exc
    build_server(authenticator, stdio_token=os.environ.get("CERTIVYN_KEY") if stdio else None).run(transport=transport)
