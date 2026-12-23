"""Usable by others (success criterion 8): a new policy gates someone else's runs with no code change."""

import runpy

import pytest

from tests.conftest import ROOT


def test_the_example_gates_its_own_runs(capsys):
    runpy.run_path(str(ROOT / "examples" / "gate_your_own_runs.py"), run_name="__main__")
    out = capsys.readouterr().out
    assert out.count("## Gate decision") == 2
    first, second = out.split("## Gate decision")[1:]
    assert first.startswith(": allow") and second.startswith(": refine")
    assert "issue:missing_check" in second


def test_the_supervisor_loop_example_runs_as_it_is(capsys):
    pytest.importorskip("langgraph")
    runpy.run_path(str(ROOT / "examples" / "supervisor_loop.py"), run_name="__main__")
    lines = [line.strip() for line in capsys.readouterr().out.splitlines()]
    assert lines == [
        "1. An agent that fixes its mistake",
        "the critic says: Quote the source word for word, or remove the quote.",
        "allowed after 2 tries",
        "2. An agent that does not",
        "waiting_for_person after 3 tries",
        "rejected by Ann Reviewer; output: None"]


def test_a_reason_that_is_too_short_leaves_the_run_waiting():
    """What docs/orchestration.md promises: a clear refusal, and the person can answer again."""
    pytest.importorskip("langgraph")
    example = runpy.run_path(str(ROOT / "examples" / "supervisor_loop.py"))
    with example["Supervisor"](example["stubborn_agent"], example["POLICY"]) as supervisor:
        run = supervisor.start("DEMO-3", {}, sources=example["SOURCES"])
        with pytest.raises(ValueError, match="at least 10 characters"):
            supervisor.resume(run.thread_id, "reject", actor="Ann Reviewer", reason="misquoted")
        assert supervisor.get(run.thread_id).status == "waiting_for_person"
        assert supervisor.resume(run.thread_id, "reject", actor="Ann Reviewer", reason="misquoted!").status == "rejected"
