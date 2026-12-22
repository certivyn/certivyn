"""The shared workflow: agent -> gate -> critic -> agent, until the gate allows the output or a person decides.

    work -> gate --allow---------> finished (allowed)
      ^       |--refine--> critique --+
      |       `--human review--> ask a person: allow -> finished (approved), reject -> finished (rejected),
      +----------------------------------------- refine -> critique

What the graph guarantees:
- An output is finished only if the gate allowed it or a named person approved it, with a reason.
- The supervisor, not the agent, sets the record id, the expected facts and the required checks. An agent cannot
  pass by leaving them out.
- Anything that breaks (the agent, the critic) goes to a person. A decision that cannot be recorded stops the run.
- Tracing to LangSmith is switched off, whatever the environment says: nothing leaves the machine.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any, Callable, Literal, Optional, TypedDict, Union
from uuid import uuid4

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from langsmith.run_helpers import tracing_context
from pydantic import Field

from certivyn.gate import gate_run
from certivyn.orchestration.critic import Critic, RuleCritic
from certivyn.policies import load_policy, policy_sha256
from certivyn.review import record_review
from certivyn.schemas.attribution import AttributionReport
from certivyn.schemas.decision import GateDecision, ReviewOutcome, ReviewRecord, _Strict
from certivyn.schemas.policy import GatePolicy
from certivyn.storage import ResultStore

Status = Literal["allowed", "approved", "rejected", "waiting_for_person", "unfinished"]
# Only the supervisor may set these on a run.
_SUPERVISOR_FIELDS = ("record_id", "expected_facts", "required_before")


class OrchestrationError(Exception):
    """The run cannot be started, resumed or found."""


class AgentRequest(_Strict):
    """What the agent is asked to do."""

    record_id: str
    task: dict[str, Any] = Field(description="Your task, as you gave it to start().")
    attempt: int = Field(ge=1)
    previous_run: Optional[dict[str, Any]] = Field(default=None, description="The agent's last try, on a retry.")
    report: Optional[AttributionReport] = Field(default=None, description="What the critic found in the last try.")
    reviewer_note: Optional[str] = Field(default=None, description="A person's reason for sending it back.")


Agent = Callable[[AgentRequest], dict[str, Any]]


class Attempt(_Strict):
    """One try: what the agent did, what the gate decided, and what followed."""

    attempt: int
    run: dict[str, Any]
    error: Optional[str] = Field(default=None, description="Why the agent or the critic failed, if one did.")
    decision: GateDecision
    review: Optional[ReviewRecord] = None
    report: Optional[AttributionReport] = None


class SupervisedRun(_Strict):
    thread_id: str
    record_id: str
    status: Status
    output: Optional[dict[str, Any]] = Field(
        default=None, description="The finished run. Set only when the status is allowed or approved.")
    attempts: list[Attempt]


class _State(TypedDict, total=False):
    # Plain JSON only, so a saved run holds data and never code.
    record_id: str
    task: dict
    checks: dict
    sources: dict
    policy_sha256: str
    attempt: int
    run: dict
    error: Optional[str]
    attempts: list
    note: Optional[str]
    status: str


def _plain(value: Any) -> Any:
    return json.loads(json.dumps(value, allow_nan=False))


class Supervisor:
    """`Supervisor(agent, policy).start("SYN-1", task)`. With `checkpoints=path`, a run survives a restart."""

    def __init__(self, agent: Agent, policy: Union[GatePolicy, dict, str, Path], *,
                 critic: Optional[Critic] = RuleCritic(), checkpoints: Union[str, Path, None] = None,
                 store: Union[str, Path, None] = None, project_id: Optional[str] = None,
                 tenant_id: Optional[str] = None, recorded_by: Optional[str] = None):
        """`critic=None` sends the agent back without advice. `store` keeps every decision and review in a run
        history (see docs/history.md) and needs `recorded_by`."""
        self.policy = load_policy(policy)
        if self.policy.run_gate is None:
            raise ValueError(f"policy {self.policy.policy_id!r} has no run_gate")
        if store is not None and not (recorded_by or "").strip():
            raise ValueError("store needs recorded_by: the person or system saving this")
        self.agent, self.critic = agent, critic
        self._policy_hash = policy_sha256(self.policy)
        self._store = store
        self._labels = {"project_id": project_id, "tenant_id": tenant_id, "recorded_by": recorded_by}
        # No pickle and no extra types: opening a checkpoint file cannot run code.
        serde = JsonPlusSerializer(pickle_fallback=False, allowed_msgpack_modules=None)
        self._db = None
        if checkpoints is None:
            saver: Any = InMemorySaver(serde=serde)
        else:
            self._db = sqlite3.connect(checkpoints, check_same_thread=False, timeout=30)
            saver = SqliteSaver(self._db, serde=serde)
        self._graph = self._build().compile(checkpointer=saver)

    def close(self) -> None:
        if self._db is not None:
            self._db.close()

    def __enter__(self) -> "Supervisor":
        return self

    def __exit__(self, *_: Any) -> None:
        self.close()

    # ---- the graph -----------------------------------------------------------------------------------

    def _build(self) -> StateGraph:
        g = StateGraph(_State)
        g.add_node("work", self._work)
        g.add_node("gate", self._gate)
        g.add_node("critique", self._critique)
        g.add_node("ask_person", self._ask_person)
        g.add_edge(START, "work")
        g.add_edge("work", "gate")
        g.add_conditional_edges("gate", lambda s: s["status"],
                                {"allowed": END, "refine": "critique", "human_review": "ask_person"})
        g.add_conditional_edges("critique", lambda s: s["status"], {"working": "work", "human_review": "ask_person"})
        g.add_conditional_edges("ask_person", lambda s: s["status"],
                                {"approved": END, "rejected": END, "refine": "critique"})
        return g

    def _work(self, s: _State) -> dict[str, Any]:
        last = s["attempts"][-1] if s["attempts"] else None
        request = AgentRequest(record_id=s["record_id"], task=_plain(s["task"]), attempt=s["attempt"],
                               previous_run=_plain(last["run"]) if last else None,
                               report=last["report"] if last else None, reviewer_note=s.get("note"))
        error = None
        try:
            answer = self.agent(request)
            if not isinstance(answer, dict):
                raise TypeError(f"the agent returned {type(answer).__name__}, not a run (a dict)")
            run = _plain(answer)
        except Exception as exc:  # noqa: BLE001 - a broken agent goes to a person, never to allow
            error = f"{type(exc).__name__}: {exc}"[:500]
            run = {}
        for name in _SUPERVISOR_FIELDS:
            run.pop(name, None)
        return {"run": {"record_id": s["record_id"], **s["checks"], **run}, "error": error}

    def _gate(self, s: _State) -> dict[str, Any]:
        run = s["run"]
        # A run that failed is judged as unreadable input, which always goes to a person.
        judged = {**run, "agent_failed": s["error"]} if s["error"] else run
        decision = gate_run(judged, self.policy, sources=s["sources"] or None, attempt=s["attempt"])
        if s["error"] and decision.outcome != "human_review":
            raise OrchestrationError("a failed run must go to a person")
        if self._store is not None:  # recorded before anything acts on it
            with ResultStore(self._store) as store:
                store.record_decision(decision, **self._labels)
        entry = {"attempt": s["attempt"], "run": run, "error": s["error"], "decision": decision.model_dump(mode="json"),
                 "review": None, "report": None}
        return {"attempts": [*s["attempts"], entry], "note": None,
                "status": {"allow": "allowed"}.get(decision.outcome, decision.outcome)}

    def _critique(self, s: _State) -> dict[str, Any]:
        last = dict(s["attempts"][-1])
        if self.critic is not None:
            decision = GateDecision.model_validate(last["decision"])
            try:
                report = self.critic.critique(_plain(last["run"]), decision, policy=self.policy,
                                              sources=s["sources"] or None)
                report = AttributionReport.model_validate(
                    report.model_dump() if isinstance(report, AttributionReport) else report)
                if report.decision_id != decision.decision_id or report.record_id != decision.subject_id:
                    raise ValueError("the report is about another decision")
                steps = last["run"].get("trajectory")
                known = {str(x.get("step_id")) for x in steps if isinstance(x, dict)} if isinstance(steps, list) else set()
                invented = {x for f in report.findings for x in f.evidence_step_ids} - known
                if invented:
                    raise ValueError(f"the report points to steps the run does not have: {', '.join(sorted(invented))}")
                last["report"] = report.model_dump(mode="json")
            except Exception as exc:  # noqa: BLE001 - bad advice must not reach the agent
                last["error"] = f"critic {getattr(self.critic, 'name', '?')}: {type(exc).__name__}: {exc}"[:500]
                return {"attempts": [*s["attempts"][:-1], last], "status": "human_review"}
        return {"attempts": [*s["attempts"][:-1], last], "attempt": s["attempt"] + 1, "status": "working"}

    def _ask_person(self, s: _State) -> dict[str, Any]:
        last = dict(s["attempts"][-1])
        # The run stops here and is saved. resume() supplies a checked review.
        review = ReviewRecord.model_validate(interrupt({"decision_id": last["decision"]["decision_id"]}))
        if self._store is not None:
            with ResultStore(self._store) as store:
                store.record_review(review, **self._labels)
        last["review"] = review.model_dump(mode="json")
        return {"attempts": [*s["attempts"][:-1], last],
                "status": {"allow": "approved", "reject": "rejected"}.get(review.outcome, "refine"),
                "note": review.reason if review.outcome == "refine" else None}

    # ---- running it ----------------------------------------------------------------------------------

    def _config(self, thread_id: str) -> dict[str, Any]:
        steps = 4 * (self.policy.run_gate.max_refinements + 2) + 10
        return {"configurable": {"thread_id": thread_id}, "recursion_limit": steps}

    def _go(self, thread_id: str, value: Any) -> SupervisedRun:
        with tracing_context(enabled=False):
            # sync: each step is saved before the next one starts.
            self._graph.invoke(value, self._config(thread_id), durability="sync")
        return self.get(thread_id)

    def _saved(self, thread_id: str) -> Any:
        return self._graph.get_state(self._config(thread_id))

    def start(self, record_id: str, task: dict[str, Any], *, expected_facts: Optional[dict[str, Any]] = None,
              required_before: Optional[list[dict[str, Any]]] = None, sources: Optional[dict[str, str]] = None,
              thread_id: Optional[str] = None) -> SupervisedRun:
        """Run the loop until it finishes or needs a person. `expected_facts`, `required_before` and `sources` are
        what the gate checks against; they are never taken from the agent."""
        thread_id = thread_id or uuid4().hex
        if self._saved(thread_id).values:
            raise OrchestrationError(f"run {thread_id!r} already exists: use resume() or continue_run()")
        checks = {k: v for k, v in (("expected_facts", expected_facts), ("required_before", required_before))
                  if v is not None}
        return self._go(thread_id, {
            "record_id": record_id, "task": _plain(task), "checks": _plain(checks), "sources": _plain(sources or {}),
            "policy_sha256": self._policy_hash, "attempt": 1, "attempts": [], "note": None, "status": "working"})

    def _open(self, thread_id: str) -> Any:
        saved = self._saved(thread_id)
        if not saved.values:
            raise OrchestrationError(f"no run {thread_id!r}")
        if saved.values["policy_sha256"] != self._policy_hash:
            raise OrchestrationError("this run started under a different policy: open it with that one")
        return saved

    def resume(self, thread_id: str, outcome: ReviewOutcome, actor: str, reason: str) -> SupervisedRun:
        """Give a person's decision on a waiting run: allow, refine (send it back once more) or reject."""
        saved = self._open(thread_id)
        if saved.next != ("ask_person",):
            raise OrchestrationError(f"run {thread_id!r} is not waiting for a person")
        last = saved.values["attempts"][-1]
        if outcome == "allow" and last["run"].get("trajectory") is None and last["run"].get("final_output") is None:
            raise OrchestrationError("the agent produced no output, so there is nothing to allow")
        review = record_review(last["decision"], outcome, actor, reason)
        return self._go(thread_id, Command(resume=review.model_dump(mode="json")))

    def continue_run(self, thread_id: str) -> SupervisedRun:
        """Carry on after a crash or restart, from the last saved step. A step that was cut off runs again."""
        saved = self._open(thread_id)
        if not saved.next or saved.next == ("ask_person",):
            return self.get(thread_id)
        return self._go(thread_id, None)

    def get(self, thread_id: str) -> SupervisedRun:
        """Where a run stands. Changes nothing."""
        saved = self._saved(thread_id)
        if not saved.values:
            raise OrchestrationError(f"no run {thread_id!r}")
        v = saved.values
        status: Status = "waiting_for_person" if saved.next == ("ask_person",) else \
            "unfinished" if saved.next else v["status"]
        done = status in ("allowed", "approved")
        return SupervisedRun(thread_id=thread_id, record_id=v["record_id"], status=status,
                             output=v["attempts"][-1]["run"] if done else None, attempts=v["attempts"])
