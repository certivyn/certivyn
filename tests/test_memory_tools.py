"""The memory over MCP: five tools, only with keys, and an agent is not believed about anything that matters."""

import asyncio
import inspect
import subprocess

import pytest

from certivyn.access import AccessError, KeyFile, Principal
from certivyn.cli import main as cli
from certivyn.memory import MemoryStore
from tests.conftest import ROOT
from tests.test_memory import GATE, KEEP, SOURCES, fact, run

pytest.importorskip("fastmcp")
from fastmcp import Client  # noqa: E402

from tests.test_access import START, _call, _env  # noqa: E402

TOOLS = {"store_fact", "retrieve_facts", "get_provenance", "forget", "audit_retrievals"}
WHY = "Screening visit 2"
KEYS = (("Agent", ["read", "save", "memory-read", "memory-save"], None), ("Reader", ["memory-read"], None), ("Auditor", ["read"], None),
        ("Officer", ["memory-forget"], None), ("Ann", ["review"], None), ("Agent A", ["memory-read", "memory-save"], "a"),
        ("Agent B", ["memory-read", "memory-save"], "b"), ("Officer B", ["memory-forget"], "b"), ("Auditor B", ["read"], "b"))


@pytest.fixture()
def served(tmp_path, monkeypatch):
    (tmp_path / "policies").mkdir()
    (tmp_path / "policies" / "g.yaml").write_text(
        "policy_id: g\nversion: 1\nrun_gate:\n  issue_outcomes: {quote_not_found: refine}\n  unlisted_issue: human_review\n", encoding="utf-8")
    (tmp_path / "keep.yaml").write_text("".join(f"{k}: {v}\n" for k, v in KEEP.items()), encoding="utf-8")
    for name, value in (("CERTIVYN_MEMORY", "m.db"), ("CERTIVYN_MEMORY_POLICY", "keep.yaml"), ("CERTIVYN_POLICY_DIR", "policies"),
                        ("CERTIVYN_STORE", "h.db")):
        monkeypatch.setenv(name, str(tmp_path / value))
    monkeypatch.setenv("CERTIVYN_MEMORY_GATE", "g")
    keys = KeyFile(tmp_path / "keys.json")
    made = {name: keys.add(name, allow, tenant_id=tenant)[0] for name, allow, tenant in KEYS}
    return lambda who, *calls: _call(keys, made[who], *calls)


def store(on=None, attempt=1, tenant=None, **kw):
    return ("store_fact", {"fact": fact(**kw), "run": on or run(), "sources": SOURCES, "attempt": attempt, "tenant_id": tenant})


def look(**kw):
    return ("retrieve_facts", {"subject_id": "SYN-1", "reason": WHY, **kw})


def tools(authenticator=None, token=None):
    from certivyn.mcp_server.server import build_server

    async def go():
        async with Client(build_server(authenticator, stdio_token=token)) as c:
            return {t.name: t for t in await c.list_tools()}

    return asyncio.run(go())


def test_the_five_tools_exist_only_with_keys_and_a_memory(tmp_path, monkeypatch, served):
    keys = KeyFile(tmp_path / "keys.json")
    token = keys.add("R", ["read"])[0]
    assert not TOOLS & set(tools())
    found = tools(keys, token)
    assert TOOLS < set(found)
    hint = {n: (found[n].annotations.model_dump(by_alias=True)["readOnlyHint"], found[n].annotations.model_dump(by_alias=True)["destructiveHint"])
            for n in TOOLS}
    assert hint == {"store_fact": (False, False), "retrieve_facts": (False, False), "get_provenance": (False, False),
                    "forget": (False, True), "audit_retrievals": (True, False)}
    monkeypatch.delenv("CERTIVYN_MEMORY")
    assert not TOOLS & set(tools(keys, token))


def test_nobody_can_name_themselves_or_choose_the_gate(tmp_path, served):
    keys = KeyFile(tmp_path / "keys.json")
    schema = {n: str(t.input_schema if hasattr(t, "input_schema") else t.inputSchema) for n, t in tools(keys, keys.add("R")[0]).items() if n in TOOLS}
    assert not any(word in schema["store_fact"] for word in ("'policy'", "'review'", "'recorded_by'", "'actor'"))
    assert not any("'actor'" in schema[n] for n in TOOLS - {"audit_retrievals"})  # there it is only a filter
    for more in ({"policy": GATE}, {"review": {"outcome": "allow"}}, {"recorded_by": "The Director"}):
        out, = served("Agent", ("store_fact", {**store()[1], **more}))
        assert isinstance(out, str) or out["saved_by"].startswith("Agent (key ")


def test_save_read_explain_forget_and_audit(served):
    saved, found = served("Agent", store(), look())
    assert saved["saved_by"].startswith("Agent (key ") and found["facts"] == [saved]
    why, = served("Reader", ("get_provenance", {"fact_id": saved["fact_id"], "reason": WHY}))
    assert why["fact"]["quotes"][0]["text"] == "eGFR 61 mL/min"
    gone, = served("Officer", ("forget", {"fact_id": saved["fact_id"], "reason": "Entered for the wrong visit"}))
    assert gone["fact_ids"] == [saved["fact_id"]] and served("Reader", look())[0]["facts"] == []
    audit, few = served("Auditor", ("audit_retrievals", {}), ("audit_retrievals", {"kind": "read", "limit": 1}))
    assert [e["type"] for e in audit["entries"]] == ["read", "forget", "provenance", "read", "save"] and audit["intact"]
    assert audit["entries"][1]["actor"].startswith("Officer (key ") and audit["entries"][1]["reason"] == "Entered for the wrong visit"
    assert (few["total"], len(few["entries"])) == (2, 1)
    assert not any(word in str(audit) for word in ("eGFR", "egfr", "'value'", "'quotes'"))


def test_each_key_does_only_what_it_may(served):
    saved, = served("Agent", store())
    calls = {"store_fact": store(key="other"), "retrieve_facts": look(), "get_provenance": ("get_provenance", {"fact_id": saved["fact_id"], "reason": WHY}),
             "forget": ("forget", {"subject_id": "SYN-1", "reason": "Not for me to do"}), "audit_retrievals": ("audit_retrievals", {})}
    may = {"Agent": TOOLS - {"forget"}, "Reader": {"retrieve_facts", "get_provenance"}, "Auditor": {"audit_retrievals"}, "Ann": set()}
    for who, allowed in may.items():
        for name, out in zip(calls, served(who, *calls.values())):
            assert isinstance(out, dict) if name in allowed else "access denied" in out, (who, name, out)
    assert served("Reader", look())[0]["facts"]  # nobody above could forget
    for name, out in zip(calls, served("Officer", *(calls[n] for n in calls if n != "forget"))):
        assert "access denied" in out


def test_a_key_that_saves_can_neither_forget_nor_review(tmp_path):
    keys = KeyFile(tmp_path / "k.json")
    for pair, message in ((["memory-save", "memory-forget"], "erase its own tracks"), (["save", "memory-forget"], "erase its own tracks"),
                          (["memory-save", "review"], "approve its own output")):
        with pytest.raises(AccessError, match=message):
            keys.add("Bot", pair)
    with pytest.raises(ValueError):  # the same for a key from another sign-on
        Principal(key_id="sso", actor="Bot", permissions=["memory-save", "memory-forget"])
    assert keys.add("Ann", ["read", "review", "memory-read", "memory-forget"])[1].permissions >= {"review", "memory-forget"}
    assert cli(["keys", "add", "--file", str(keys.path), "--actor", "Bot", "--allow", "memory-save", "memory-forget"]) == 1


def test_old_keys_cannot_use_the_memory(served):
    """A key made before 0.4 has read or save. Neither opens the facts."""
    assert all("access denied" in out for out in served("Auditor", look(), store()))


def test_a_run_sent_to_a_person_needs_that_persons_saved_approval(served):
    wrong = run("made up words")
    keep = ("save_run", {"run": wrong, "policy": "g", "sources": SOURCES})
    assert "no person approved" in served("Agent", store(on=wrong))[0]
    entry, refused = served("Agent", keep, store(on=wrong))
    assert "no person approved" in refused

    def review(outcome):
        out, = served("Ann", ("save_review", {"decision_id": entry["decision"]["decision_id"], "outcome": outcome, "reason": "Read the chart."}))
        return out["review"]["review_id"]

    review("reject")
    assert "was reject" in served("Agent", store(on=wrong))[0]
    approved = review("allow")
    again, saved = served("Agent", store(on=wrong, attempt=2), store(on=wrong))
    assert "no person approved" in again and saved["review_id"] == approved
    review("reject")  # the last word counts
    assert "was reject" in served("Agent", store(on=wrong, key="second"))[0]


def test_an_approval_in_a_changed_history_does_not_count(tmp_path, served):
    import sqlite3

    wrong = run("made up words")
    entry, = served("Agent", ("save_run", {"run": wrong, "policy": "g", "sources": SOURCES}))
    served("Ann", ("save_review", {"decision_id": entry["decision"]["decision_id"], "outcome": "allow", "reason": "Read the chart."}))
    db = sqlite3.connect(tmp_path / "h.db")
    for name, in db.execute("SELECT name FROM sqlite_master WHERE type = 'trigger'").fetchall():
        db.execute(f"DROP TRIGGER {name}")
    assert db.execute("UPDATE entries SET prev_hash = 'x' WHERE seq = 2").rowcount == 1
    db.commit()
    db.close()
    assert "cannot be trusted" in served("Agent", store(on=wrong))[0]


def test_the_same_patient_code_at_two_sites_is_never_mixed(tmp_path, served):
    a, = served("Agent A", store(value=61))
    b, = served("Agent B", store(value=62))
    assert (a["tenant_id"], b["tenant_id"]) == ("a", "b")
    seen, asked, by_id = served("Agent B", look(), look(tenant_id="a"), ("get_provenance", {"fact_id": a["fact_id"], "reason": WHY}))
    assert [f["value"] for f in seen["facts"]] == [62] and "another tenant" in asked and "there is no fact" in by_id
    for key in ({"derived_from": [a["fact_id"]], "key": "x"}, {"replaces": a["fact_id"]}):
        assert "not saved" in served("Agent B", store(**key))[0]
    refused, gone = served("Officer B", ("forget", {"fact_id": a["fact_id"], "reason": "Not my site at all"}),
                           ("forget", {"subject_id": "SYN-1", "reason": "Consent withdrawn here"}))
    assert isinstance(refused, str) and gone["fact_ids"] == [b["fact_id"]]
    assert served("Agent A", look())[0]["facts"] == [a] and served("Agent", look())[0]["facts"] == []
    assert {e["tenant_id"] for e in served("Auditor B", ("audit_retrievals", {}))[0]["entries"]} == {"b"}
    assert [f["value"] for f in served("Agent", look(tenant_id="a"))[0]["facts"]] == [61]
    with MemoryStore(tmp_path / "m.db") as m:
        assert m.verify().ok


def test_an_approval_from_another_site_does_not_count(served):
    wrong = run("made up words")
    entry, = served("Agent", ("save_run", {"run": wrong, "policy": "g", "sources": SOURCES, "tenant_id": "a"}))
    served("Ann", ("save_review", {"decision_id": entry["decision"]["decision_id"], "outcome": "allow", "reason": "Read the chart."}))
    assert "no person approved" in served("Agent B", store(on=wrong))[0] and served("Agent A", store(on=wrong))[0]["review_id"]


@pytest.mark.parametrize("missing, call, message", [
    ("CERTIVYN_MEMORY_POLICY", store(), "no memory policy"), ("CERTIVYN_MEMORY_POLICY", look(), "no memory policy"),
    ("CERTIVYN_MEMORY_GATE", store(), "no gate policy is chosen")])
def test_a_missing_setting_refuses_instead_of_guessing(served, monkeypatch, missing, call, message):
    monkeypatch.delenv(missing)
    assert message in served("Agent", call)[0]


def test_a_change_to_the_memory_file_shows_in_the_audit(tmp_path, served):
    import sqlite3

    served("Agent", store())
    db = sqlite3.connect(tmp_path / "m.db")
    db.execute("UPDATE facts SET body = replace(body, '61', '16')")
    db.commit()
    db.close()
    audit, found = served("Agent", ("audit_retrievals", {}), look())
    assert audit["intact"] is False and "was changed" in audit["problem"] and isinstance(found, str)


@pytest.mark.parametrize("env, message", [
    ({}, "a memory is not served without keys"), ({"MCP_TRANSPORT": "http"}, "a memory is not served without keys"),
    ({"CERTIVYN_KEYS_FILE": "keys.json", "CERTIVYN_MEMORY_POLICY": "missing.yaml"}, "cannot read the memory policy"),
    ({"CERTIVYN_KEYS_FILE": "keys.json", "CERTIVYN_MEMORY_GATE": "nobody"}, "no policy named")])
def test_the_server_refuses_to_start_with_an_unsafe_memory(tmp_path, env, message):
    KeyFile(tmp_path / "keys.json").add("Ann")
    done = subprocess.run(START, env=_env(CERTIVYN_MEMORY="m.db", **env), cwd=tmp_path, capture_output=True, text=True, timeout=60,
                          stdin=subprocess.DEVNULL)
    assert done.returncode == 1 and message in done.stderr


def test_the_docs_name_every_tool_and_setting():
    from certivyn.mcp_server import server

    text = (ROOT / "docs" / "mcp_tools.md").read_text(encoding="utf-8")
    assert all(f"`{t}`" in text for t in TOOLS)
    access = (ROOT / "docs" / "access.md").read_text(encoding="utf-8")
    for name in ("CERTIVYN_MEMORY", "CERTIVYN_MEMORY_POLICY", "CERTIVYN_MEMORY_GATE"):
        assert name in inspect.getsource(server) and f"`{name}`" in access
