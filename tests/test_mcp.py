"""MCP server: thirteen tools, all labelled read-only and closed-world, used the way an MCP client does."""

import asyncio
import json

import pytest

from certivyn.policies import EXAMPLES_DIR
from tests.conftest import AGENT, SCREENING_PACKS, TRAJECTORY_PACK

AGENT_FILE = EXAMPLES_DIR / f"{AGENT}.yaml"
fastmcp = pytest.importorskip("fastmcp")

HINTS = ("readOnlyHint", "destructiveHint", "idempotentHint", "openWorldHint")


def _session(fn):
    from fastmcp import Client

    from certivyn.mcp_server.server import build_server

    async def go():
        async with Client(build_server()) as client:
            return await fn(client)

    return asyncio.run(go())


def test_thirteen_tools_labelled_read_only():
    tools = _session(lambda c: c.list_tools())
    assert sorted(t.name for t in tools) == [
        "compare_runs", "critique_run", "explain_decision", "gate_release", "gate_run", "gate_runs", "get_metric_trend",
        "list_alerts", "list_policies", "list_runs", "record_review", "validate_policy", "verify_history"]
    for t in tools:
        wire = t.annotations.model_dump(mode="json", by_alias=True, exclude_none=True)
        assert wire.get("title"), t.name
        assert {k: wire.get(k) for k in HINTS} == {"readOnlyHint": True, "destructiveHint": False,
                                                   "idempotentHint": True, "openWorldHint": False}, t.name


def test_policies_by_name(monkeypatch, tmp_path):
    (tmp_path / "mine.yaml").write_text("policy_id: mine\nversion: 1\nrelease_gate: {max_fnr: 0.2}\n", encoding="utf-8")
    monkeypatch.setenv("CERTIVYN_POLICY_DIR", str(tmp_path))
    res = _session(lambda c: c.call_tool("list_policies", {}))
    names = [p["policy_id"] for p in res.structured_content["result"]]
    assert names == ["eligibility-agent", "eligibility-screener", "mine"]


def test_gate_a_run_and_explain_it(agent_runs):
    runs, sources = agent_runs[f"{TRAJECTORY_PACK}/planted_faults"]
    run = next(r for r in runs if r["record_id"] == "SYN-00026")

    async def go(c):
        decision = (await c.call_tool("gate_run", {"run": run, "policy": AGENT, "sources": sources})).structured_content
        text = (await c.call_tool("explain_decision", {"decision": decision})).data
        review = (await c.call_tool("record_review", {"decision": decision, "outcome": "reject", "actor": "Ann Reviewer",
                                                      "reason": "Wrong eGFR at the decision."})).structured_content
        return decision, text, review

    decision, text, review = _session(go)
    assert decision["outcome"] == "human_review" and "Sent to a person" in text
    assert review["decision_id"] == decision["decision_id"] and review["actor"] == "Ann Reviewer"


def test_gate_a_release_from_a_pack():
    res = _session(lambda c: c.call_tool("gate_release", {"policy": "eligibility-screener",
                                                         "pack_id": SCREENING_PACKS[1], "run_id": "template"}))
    assert res.structured_content["outcome"] == "refine"


def test_a_bad_policy_is_refused_with_every_problem():
    from fastmcp.exceptions import ToolError

    bad = {"policy_id": "x", "version": 1, "run_gate": {"issue_outcomes": {"missing_chek": "refine"}}}
    check = _session(lambda c: c.call_tool("validate_policy", {"policy": bad})).structured_content
    assert check["ok"] is False and check["problems"][0]["field"] == "run_gate.issue_outcomes.missing_chek"
    with pytest.raises(ToolError) as err:
        _session(lambda c: c.call_tool("gate_run", {"run": {"record_id": "a"}, "policy": bad}))
    assert "missing_chek" in str(err.value)
    with pytest.raises(ToolError):
        _session(lambda c: c.call_tool("gate_run", {"run": {"record_id": "a"}, "policy": "no-such-policy"}))


def test_decisions_over_mcp_match_python(agent_runs):
    from certivyn import gate_run
    from tests.conftest import example

    runs, sources = agent_runs[f"{TRAJECTORY_PACK}/planted_faults"]
    over_mcp = _session(lambda c: c.call_tool("gate_run", {"run": runs[3], "policy": AGENT, "sources": sources}))
    direct = gate_run(runs[3], example(AGENT), sources=sources).model_dump(mode="json")
    assert json.dumps(over_mcp.structured_content, sort_keys=True) == json.dumps(direct, sort_keys=True)


def test_history_tools_read_the_configured_store_and_change_nothing(monkeypatch, tmp_path, reports):
    from fastmcp.exceptions import ToolError

    from certivyn import ResultStore, gate_release
    from tests.conftest import SCREENER, example

    monkeypatch.delenv("CERTIVYN_STORE", raising=False)
    with pytest.raises(ToolError, match="CERTIVYN_STORE"):
        _session(lambda c: c.call_tool("list_runs", {}))
    path = tmp_path / "h.db"
    monkeypatch.setenv("CERTIVYN_STORE", str(path))
    with pytest.raises(ToolError, match="no history"):
        _session(lambda c: c.call_tool("list_runs", {}))
    with ResultStore(path) as store:
        for run in ("template", "precise"):
            report = reports[(SCREENING_PACKS[1], run)]
            store.record_decision(gate_release(report, example(SCREENER), subject_id=run), report)
    before = path.read_bytes()

    async def go(c):
        listed = await c.call_tool("list_runs", {"kind": "release"})
        compared = await c.call_tool("compare_runs", {"first": "template", "second": 2})
        trend = await c.call_tool("get_metric_trend", {"metric": "fnr"})
        verified = await c.call_tool("verify_history", {})
        return [r.structured_content for r in (listed, compared, trend, verified)]

    listed, compared, trend, verified = _session(go)
    assert listed["total"] == 2 and trend["change"] == "better" and verified["ok"] is True
    assert compared["second"]["subject_id"] == "precise"
    assert path.read_bytes() == before


def test_critique_a_run(agent_runs):
    from certivyn import critique_run

    runs, sources = agent_runs[f"{TRAJECTORY_PACK}/planted_faults"]
    run = next(r for r in runs if r["record_id"] == "SYN-00026")
    got = _session(lambda c: c.call_tool("critique_run", {"run": run, "policy": AGENT, "sources": sources})).structured_content
    assert got == critique_run(run, AGENT_FILE, sources=sources).model_dump(mode="json") and got["findings"]
