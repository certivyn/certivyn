"""The supervised loop, driven by fake agents: no model is called."""

import json
import socket
import subprocess
import sys

import pytest

from certivyn import ResultStore, StoreError, gate_run
from certivyn.orchestration import RuleCritic
from certivyn.schemas.attribution import AttributionFinding, AttributionReport
from tests.conftest import AGENT, ROOT, TRAJECTORY_PACK, example

pytest.importorskip("langgraph")
from certivyn.orchestration import OrchestrationError, Supervisor  # noqa: E402

RULES = [{"action": {"effect": "decide"}, "requires": [{"tool_name": "Read_Vitals"}]}]
POLICY = {"policy_id": "loop", "version": 1, "run_gate": {
    "issue_outcomes": {"missing_check": "refine", "step_error": "refine", "fact_mismatch": "human_review"},
    "unlisted_issue": "human_review", "max_refinements": 2}}


def step(sid, **more):
    return {"step_id": sid, "action_type": "tool_call", "effect": "read", **more}


def answer(checked=True, value=5, **more):
    check = [step("v", tool_name="Read_Vitals", facts={"score": value})] if checked else []
    return {"trajectory": [*check, {"step_id": "d", "action_type": "decision", "effect": "decide", "label": "ready",
                                    "facts": {"score": value}}], **more}


GOOD, SKIPPED, WRONG = answer(), answer(checked=False), answer(value=9)


class Fake:
    """Gives these answers in turn (the last one repeats) and remembers what it was asked."""

    def __init__(self, *answers):
        self.answers, self.asked = answers, []

    def __call__(self, request):
        self.asked.append(request)
        reply = self.answers[min(len(self.asked), len(self.answers)) - 1]
        if isinstance(reply, Exception):
            raise reply
        return reply


def start(sup, **more):
    return sup.start("R1", {"ask": "decide"}, expected_facts={"score": 5}, required_before=RULES, thread_id="t", **more)


def test_a_good_run_is_allowed_at_once():
    run = start(Supervisor(Fake(GOOD), POLICY))
    assert run.status == "allowed" and len(run.attempts) == 1 and run.output["trajectory"] == GOOD["trajectory"]


def test_the_agent_gets_the_critics_report_and_its_last_try():
    agent = Fake(SKIPPED, GOOD)
    run = start(Supervisor(agent, POLICY))
    assert run.status == "allowed" and [a.decision.outcome for a in run.attempts] == ["refine", "allow"]
    first, second = agent.asked
    assert (first.attempt, first.report, first.previous_run) == (1, None, None)
    finding, = second.report.findings
    assert second.attempt == 2 and second.previous_run["trajectory"] == SKIPPED["trajectory"]
    assert (finding.category, finding.evidence_step_ids, finding.severity) == ("missing_check", ["d"], "fixable")
    assert "Before step d, complete: tool_name=Read_Vitals." in finding.suggested_fix
    assert second.report.decision_id == run.attempts[0].decision.decision_id


def test_without_a_critic_the_agent_retries_without_advice():
    agent = Fake(SKIPPED, GOOD)
    assert start(Supervisor(agent, POLICY, critic=None)).status == "allowed"
    assert agent.asked[1].report is None


def test_the_retry_limit_comes_from_the_policy():
    agent = Fake(SKIPPED)
    run = start(Supervisor(agent, POLICY))
    assert run.status == "waiting_for_person" and run.output is None and len(agent.asked) == 3
    assert run.attempts[-1].decision.reasons[-1].rule == "refinements:limit"


def test_a_long_retry_limit_does_not_hit_the_graphs_own_limit():
    policy = {**POLICY, "run_gate": {**POLICY["run_gate"], "max_refinements": 40}}
    assert len(start(Supervisor(Fake(SKIPPED), policy)).attempts) == 41


@pytest.mark.parametrize("outcome, status", [("allow", "approved"), ("reject", "rejected")])
def test_a_person_decides(outcome, status):
    sup = Supervisor(Fake(WRONG), POLICY)
    assert start(sup).status == "waiting_for_person"
    run = sup.resume("t", outcome, "Ann", "Checked the chart by hand.")
    assert run.status == status and run.attempts[-1].review.actor == "Ann"
    assert (run.output is not None) == (outcome == "allow")
    assert run.attempts[-1].decision.outcome == "human_review"  # the review does not edit the decision
    with pytest.raises(OrchestrationError, match="not waiting"):
        sup.resume("t", outcome, "Ann", "Checked the chart by hand.")


def test_a_person_can_send_it_back_with_a_note():
    agent = Fake(WRONG, GOOD)
    sup = Supervisor(agent, POLICY)
    start(sup)
    run = sup.resume("t", "refine", "Ann", "Read the second page of the chart.")
    assert run.status == "allowed" and agent.asked[1].reviewer_note == "Read the second page of the chart."
    assert agent.asked[1].report.findings[0].severity == "needs_person"


@pytest.mark.parametrize("actor, reason", [("", "Checked the chart by hand."), ("Ann", "ok")])
def test_a_review_needs_a_name_and_a_reason(actor, reason):
    sup = Supervisor(Fake(WRONG), POLICY)
    start(sup)
    with pytest.raises(ValueError):
        sup.resume("t", "allow", actor, reason)
    assert sup.get("t").status == "waiting_for_person"


@pytest.mark.parametrize("cheat", [
    {"expected_facts": {"score": 9}}, {"required_before": []}, {"expected_facts": None, "required_before": None},
    {"record_id": "R2", "expected_facts": {}}])
def test_an_agent_cannot_change_what_it_is_checked_against(cheat):
    run = start(Supervisor(Fake(answer(checked=False, value=9, **cheat)), POLICY))
    assert run.status == "waiting_for_person" and run.record_id == run.attempts[0].decision.subject_id == "R1"
    assert {r.rule for r in run.attempts[0].decision.reasons} >= {"issue:missing_check", "issue:fact_mismatch"}


@pytest.mark.parametrize("broken", [
    RuntimeError("boom"), None, "done", [], {"trajectory": object()}, {"trajectory": float("nan")}, {"trajectory": "x"}, {},
    {"unknown_field": 1}])
def test_a_broken_agent_goes_to_a_person_and_never_to_allow(broken):
    sup = Supervisor(Fake(broken), POLICY)
    assert start(sup).status == "waiting_for_person" and sup.get("t").output is None


def test_nothing_can_be_allowed_when_the_agent_gave_nothing():
    sup = Supervisor(Fake(RuntimeError("boom"), GOOD), POLICY)
    assert "RuntimeError: boom" in start(sup).attempts[0].error
    with pytest.raises(OrchestrationError, match="nothing to allow"):
        sup.resume("t", "allow", "Ann", "Looks fine to me.")
    assert sup.resume("t", "refine", "Ann", "Please try once more.").status == "allowed"


def _critic(make):
    return type("Bad", (), {"name": "bad", "critique": lambda self, run, decision, **_: make(decision)})()


def _report(decision, steps=(), **more):
    data = {"decision_id": decision.decision_id, "record_id": decision.subject_id, "critic": "bad", "findings": [
        AttributionFinding(category="x", evidence_step_ids=list(steps), observed="x", severity="fixable", suggested_fix="x")]}
    return AttributionReport(**{**data, **more})


@pytest.mark.parametrize("make, message", [
    (lambda d: 1 / 0, "ZeroDivisionError"), (lambda d: None, "Error"), (lambda d: {"findings": []}, "ValidationError"),
    (lambda d: _report(d, ["s99"]), "steps the run does not have: s99"),
    (lambda d: _report(d, decision_id="other"), "another decision")])
def test_bad_advice_never_reaches_the_agent(make, message):
    agent = Fake(SKIPPED, GOOD)
    run = start(Supervisor(agent, POLICY, critic=_critic(make)))
    assert run.status == "waiting_for_person" and len(agent.asked) == 1 and message in run.attempts[0].error


def test_another_critic_can_be_plugged_in():
    agent = Fake(SKIPPED, GOOD)
    assert start(Supervisor(agent, POLICY, critic=_critic(lambda d: _report(d, ["d"])))).status == "allowed"
    assert agent.asked[1].report.critic == "bad"


def test_a_waiting_run_survives_a_restart(tmp_path):
    file = tmp_path / "runs.db"
    with Supervisor(Fake(WRONG), POLICY, checkpoints=file) as sup:
        start(sup)
    code = ("import sys; from tests.test_orchestration import *\n"
            f"sup = Supervisor(Fake(GOOD), POLICY, checkpoints={str(file)!r})\n"
            "assert sup.get('t').status == 'waiting_for_person'\n"
            "print(sup.resume('t', 'refine', 'Ann', 'Read it once more.').status)")
    done = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=120)
    assert done.stdout.strip() == "allowed", done.stderr[-800:]


def test_a_run_cut_off_in_the_middle_carries_on(tmp_path):
    class Killed(BaseException):
        """Stands for a crash or Ctrl+C: not something the loop may swallow."""

    file, calls = tmp_path / "runs.db", []

    def agent(request):
        calls.append(request.attempt)
        if calls == [1, 2]:
            raise Killed
        return SKIPPED if request.attempt == 1 else GOOD

    with Supervisor(agent, POLICY, checkpoints=file) as sup:
        with pytest.raises(Killed):
            start(sup)
        assert sup.get("t").status == "unfinished" and sup.get("t").output is None
    with Supervisor(agent, POLICY, checkpoints=file) as sup:
        run = sup.continue_run("t")
        assert run.status == "allowed" and calls == [1, 2, 2] and len(run.attempts) == 2
        assert sup.continue_run("t") == run  # nothing left to do


def test_runs_are_not_mixed_up_or_moved_to_another_policy(tmp_path):
    file = tmp_path / "runs.db"
    with Supervisor(Fake(WRONG), POLICY, checkpoints=file) as sup:
        start(sup)
        with pytest.raises(OrchestrationError, match="already exists"):
            start(sup)
        for call in (sup.get, sup.continue_run):
            with pytest.raises(OrchestrationError, match="no run"):
                call("nope")
    with Supervisor(Fake(GOOD), {**POLICY, "version": 2}, checkpoints=file) as sup:
        with pytest.raises(OrchestrationError, match="different policy"):
            sup.resume("t", "allow", "Ann", "Checked the chart by hand.")


def test_every_decision_and_review_is_recorded(tmp_path):
    db = tmp_path / "h.db"
    with pytest.raises(ValueError, match="recorded_by"):
        Supervisor(Fake(GOOD), POLICY, store=db)
    sup = Supervisor(Fake(SKIPPED, WRONG), POLICY, store=db, project_id="p", recorded_by="loop")
    start(sup)
    sup.resume("t", "reject", "Ann", "Wrong value at the decision.")
    with ResultStore(db, read_only=True) as store:
        entries = list(store.entries())
        assert [e.type for e in entries] == ["decision", "decision", "review"] and store.verify().ok
        assert [e.decision.outcome for e in entries[:2]] == ["refine", "human_review"]
        assert {(e.project_id, e.recorded_by) for e in entries} == {("p", "loop")}


def test_a_decision_that_cannot_be_recorded_is_never_finished(tmp_path):
    bad = tmp_path / "notes.txt"
    bad.write_text("not a history " * 100, encoding="utf-8")
    sup = Supervisor(Fake(GOOD), POLICY, store=bad, recorded_by="loop")
    with pytest.raises(StoreError):
        start(sup)
    assert sup.get("t").status == "unfinished" and sup.get("t").output is None


def test_nothing_is_traced_or_sent_even_when_langsmith_is_switched_on(monkeypatch):
    for name in ("LANGSMITH_TRACING", "LANGCHAIN_TRACING_V2", "LANGSMITH_TRACING_V2"):
        monkeypatch.setenv(name, "true")
    monkeypatch.setenv("LANGSMITH_API_KEY", "not-a-key")
    tried = []
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: tried.append(a[0]) or (_ for _ in ()).throw(OSError("blocked")))
    from langsmith import run_trees, utils

    utils.get_env_var.cache_clear()
    made = []
    monkeypatch.setattr(run_trees.RunTree, "post", lambda self, *a, **k: made.append(self.name))
    try:
        assert start(Supervisor(Fake(SKIPPED, GOOD), POLICY)).status == "allowed"
    finally:
        utils.get_env_var.cache_clear()
    assert tried == [] and made == []


class Payload:
    """Stands for a harmful object hidden in a checkpoint file."""

    built = []

    def __init__(self, x=0):
        Payload.built.append(x)


def test_opening_a_saved_run_cannot_build_other_objects(tmp_path):
    import ormsgpack
    from langgraph.checkpoint.serde.jsonplus import EXT_CONSTRUCTOR_SINGLE_ARG

    packed = ormsgpack.packb(ormsgpack.Ext(EXT_CONSTRUCTOR_SINGLE_ARG, ormsgpack.packb([__name__, "Payload", 1])))
    with Supervisor(Fake(WRONG), POLICY, checkpoints=tmp_path / "runs.db") as sup:
        start(sup)
        sup._graph.checkpointer.serde.loads_typed(("msgpack", packed))
    assert Payload.built == []


def test_the_loop_on_every_reference_run(agent_runs):
    """An agent that makes the planted mistake first and then works cleanly."""
    faulty, sources = agent_runs[f"{TRAJECTORY_PACK}/planted_faults"]
    clean = {r["record_id"]: r for r in agent_runs[f"{TRAJECTORY_PACK}/clean"][0]}
    planted = {r["record_id"]: r for r in faulty}
    policy = example(AGENT)
    sup = Supervisor(lambda q: (planted if q.attempt == 1 else clean)[q.record_id], policy)
    got = {}
    for r in faulty:
        run = sup.start(r["record_id"], {}, expected_facts=r["expected_facts"], required_before=r["required_before"],
                        sources=sources)
        got[(run.status, len(run.attempts))] = got.get((run.status, len(run.attempts)), 0) + 1
        assert run.attempts[0].decision == gate_run(r, policy, sources=sources)  # the loop decides exactly as the gate
    assert got == {("allowed", 1): 415, ("allowed", 2): 50, ("waiting_for_person", 1): 35}


def test_the_critic_explains_every_issue_the_same_way_every_time(agent_runs):
    runs, sources = agent_runs[f"{TRAJECTORY_PACK}/planted_faults"]
    policy, seen = example(AGENT), set()
    for r in runs:
        decision = gate_run(r, policy, sources=sources)
        report = RuleCritic().critique(r, decision, policy=policy, sources=sources)
        assert report == RuleCritic().critique(json.loads(json.dumps(r)), decision, policy=policy, sources=sources)
        issues = [x.rule.removeprefix("issue:") for x in decision.reasons if x.rule.startswith("issue:")]
        assert [f.category for f in report.findings] == issues
        assert all(f.evidence_step_ids for f in report.findings), report
        seen |= set(issues)
    assert len(seen) == 6


def test_certivyn_works_without_langgraph():
    code = ("import sys\nfor m in ('langgraph', 'langsmith', 'langchain_core'): sys.modules[m] = None\n"
            "import certivyn\nfrom certivyn.orchestration import RuleCritic\n"
            "try:\n    from certivyn.orchestration import Supervisor\n"
            "except ImportError as e: print(e)")
    done = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=60)
    assert "certivyn[orchestration]" in done.stdout, done.stderr
    lazy = "import sys, certivyn; print(any(m.startswith(('langgraph', 'langsmith')) for m in sys.modules))"
    assert subprocess.run([sys.executable, "-c", lazy], cwd=ROOT, capture_output=True, text=True, timeout=60).stdout.strip() == "False"


def test_the_documented_example_runs(tmp_path):
    text = (ROOT / "docs" / "orchestration.md").read_text(encoding="utf-8").split("```python")[1].split("```")[0]
    policy = tmp_path / "my-policy.yaml"
    policy.write_text("policy_id: p\nversion: 1\nrun_gate: {issue_outcomes: {fact_mismatch: human_review}}\n", encoding="utf-8")
    text = text.replace("[...]", "[{'step_id': 'd', 'action_type': 'decision', 'effect': 'decide', 'label': 'eligible',"
                                 " 'facts': {'egfr': 28}}]")
    text = text.replace("my-policy.yaml", policy.as_posix()).replace("runs.db", (tmp_path / "runs.db").as_posix())
    space = {"protocol_text": "eGFR at least 45"}
    exec(text, space)
    assert space["run"].status == "rejected" and space["run"].output is None
