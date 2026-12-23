"""API keys: no key, no tool. Tested in memory and against a real server over HTTP."""

import asyncio
import json
import os
import socket
import subprocess
import sys
import time

import pytest

from certivyn import ResultStore
from certivyn.access import AccessError, KeyFile, Principal
from certivyn.cli import main as cli
from tests.conftest import AGENT, ROOT, SCREENER, SCREENING_PACKS, TRAJECTORY_PACK

pytest.importorskip("fastmcp")
from fastmcp import Client  # noqa: E402
from fastmcp.exceptions import ToolError  # noqa: E402

READ_ONLY = {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False}
SAVING = {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False, "openWorldHint": False}


@pytest.fixture()
def keys(tmp_path):
    return KeyFile(tmp_path / "keys.json")


def test_a_key_is_never_saved_only_its_fingerprint(keys):
    token, record = keys.add("Ann Reviewer", ["read", "review"], tenant_id="site-a")
    text = keys.path.read_text(encoding="utf-8")
    assert token.startswith("cvn_") and len(token) > 40
    assert token not in text and token[4:] not in text and record.key_sha256 in text
    who = keys.authenticate(token)
    assert (who.actor, who.tenant_id, who.permissions) == ("Ann Reviewer", "site-a", {"read", "review"})
    assert keys.add("Bot")[0] != token
    if os.name == "posix":
        assert keys.path.stat().st_mode & 0o077 == 0


def test_wrong_and_revoked_keys_do_not_work(keys):
    token, record = keys.add("Ann")
    other, _ = keys.add("Ben")
    for bad in ("", " ", token[:-1], token + "x", token.upper(), record.key_sha256, record.key_id):
        assert keys.authenticate(bad) is None, bad
    keys.revoke(record.key_id)
    assert keys.authenticate(token) is None and keys.authenticate(other).actor == "Ben"
    with pytest.raises(AccessError):
        keys.revoke("nope")


def test_one_key_cannot_save_and_review(keys):
    with pytest.raises(AccessError, match="must not approve its own output"):
        keys.add("Bot", ["save", "review"])
    assert not keys.path.exists()


def test_a_broken_key_file_is_an_error_that_does_not_repeat_its_content(keys):
    keys.path.write_text('{"keys": [{"key": "cvn_pasted_by_mistake"}]}', encoding="utf-8")
    with pytest.raises(AccessError) as err:
        keys.authenticate("cvn_x")
    assert "pasted" not in str(err.value)


def _call(auth, token, *calls):
    """Each call is (tool, arguments); returns each result, or the refusal's text."""
    from certivyn.mcp_server.server import build_server

    async def go():
        out = []
        async with Client(build_server(auth, stdio_token=token)) as c:
            for name, args in calls:
                try:
                    out.append((await c.call_tool(name, args)).structured_content)
                except ToolError as exc:
                    out.append(str(exc))
        return out

    return asyncio.run(go())


@pytest.fixture()
def served(tmp_path, monkeypatch, keys, reports):
    monkeypatch.setenv("CERTIVYN_STORE", str(tmp_path / "h.db"))
    made = {name: keys.add(name, allow, tenant_id=tenant)[0] for name, allow, tenant in (
        ("Reader", ["read"], None), ("Agent A", ["read", "save"], "a"), ("Agent B", ["read", "save"], "b"),
        ("Ann", ["read", "review"], "a"), ("Ben", ["review"], "b"))}
    return keys, made, reports[(SCREENING_PACKS[1], "template")]


def release(report, **more):
    return ("save_release", {"report": report, "policy": SCREENER, "subject_id": "v1", "project_id": "t2d", **more})


def test_no_valid_key_means_no_tool_and_no_list_of_tools(served):
    from certivyn.mcp_server.server import build_server

    keys, _, report = served
    everything = [("list_policies", {}), ("gate_run", {"run": {}, "policy": AGENT}), ("list_runs", {}),
                  ("verify_history", {}), release(report)]
    for token in (None, "", "cvn_wrong"):
        assert all("access denied" in r for r in _call(keys, token, *everything))

        async def names():
            async with Client(build_server(keys, stdio_token=token)) as c:
                return await c.list_tools()

        with pytest.raises(Exception):  # FastMCP 4 words this refusal itself
            asyncio.run(names())


def test_if_the_check_itself_fails_nobody_gets_in(served):
    keys, made, _ = served
    keys.path.write_text("broken", encoding="utf-8")
    assert "cannot be checked" in _call(keys, made["Reader"], ("list_policies", {}))[0]


def test_each_key_does_only_what_it_may(served):
    keys, made, report = served
    saved, = _call(keys, made["Agent A"], release(report))
    review = ("save_review", {"decision_id": saved["decision"]["decision_id"], "outcome": "reject",
                              "reason": "Misses patients with obesity."})
    assert "may not save" in _call(keys, made["Reader"], release(report))[0]
    assert "may not review" in _call(keys, made["Agent A"], review)[0]
    refused = _call(keys, made["Ben"], ("list_runs", {}), review)
    assert "may not read" in refused[0] and "no such decision" in refused[1]  # another tenant's decision
    done, = _call(keys, made["Ann"], review)
    assert done["review"]["actor"] == "Ann" and done["recorded_by"].startswith("Ann (key ")
    assert saved["recorded_by"].startswith("Agent A (key ") and saved["alerts"]


def test_a_reviewer_cannot_sign_as_someone_else(served):
    keys, made, report = served
    saved, = _call(keys, made["Agent A"], release(report))
    out, = _call(keys, made["Ann"], ("save_review", {"decision_id": saved["decision"]["decision_id"], "outcome": "allow",
                                                    "reason": "Looks fine to me.", "actor": "The Director"}))
    assert isinstance(out, str) or out["review"]["actor"] == "Ann"


def test_a_tenants_key_sees_and_saves_only_there(served):
    keys, made, report = served
    entry = _call(keys, made["Agent A"], release(report))[0]
    assert entry["tenant_id"] == "a"
    b = _call(keys, made["Agent B"], ("list_runs", {}), ("list_runs", {"tenant_id": "a"}), ("list_alerts", {}),
              ("compare_runs", {"first": 1, "second": 1}), ("get_metric_trend", {"metric": "fnr"}),
              release(report, tenant_id="a"))
    assert b[0]["total"] == 0 and b[2]["total"] == 0
    assert "another tenant" in b[1] and "another tenant" in b[5]
    assert "not a decision" in b[3] and "no stored measurement" in b[4] and "accuracy" not in b[4]
    assert _call(keys, made["Reader"], ("list_runs", {}))[0]["total"] == 1


def test_a_revoked_key_stops_during_a_session(served):
    from certivyn.mcp_server.server import build_server

    keys, made, _ = served

    async def go():
        async with Client(build_server(keys, stdio_token=made["Reader"])) as c:
            await c.call_tool("list_policies", {})
            keys.revoke(next(k.key_id for k in keys.records() if k.actor == "Reader"))
            with pytest.raises(ToolError, match="access denied"):
                await c.call_tool("list_policies", {})

    asyncio.run(go())


def test_saving_makes_the_decision_itself(served, agent_runs):
    """There is no way to hand over a finished decision: the server gates the run."""
    keys, made, _ = served
    runs, sources = agent_runs[f"{TRAJECTORY_PACK}/planted_faults"]
    run = next(r for r in runs if r["record_id"] == "SYN-00026")
    entry, = _call(keys, made["Agent A"], ("save_run", {"run": run, "policy": AGENT, "sources": sources}))
    assert entry["decision"]["outcome"] == "human_review"
    with ResultStore(os.environ["CERTIVYN_STORE"], read_only=True) as store:
        assert store.verify().ok


def test_saving_tools_exist_only_with_keys_and_are_labelled(served):
    from certivyn.mcp_server.server import build_server

    keys, made, _ = served

    async def tools(server):
        async with Client(server) as c:
            return {t.name: t.annotations.model_dump(mode="json", by_alias=True, exclude_none=True) for t in await c.list_tools()}

    open_ = asyncio.run(tools(build_server()))
    closed = asyncio.run(tools(build_server(keys, stdio_token=made["Reader"])))
    assert set(closed) - set(open_) == {"save_run", "save_release", "save_review"}
    for name, hints in closed.items():
        assert {k: hints[k] for k in READ_ONLY} == (SAVING if name.startswith("save_") else READ_ONLY), name


def test_another_sign_on_can_be_plugged_in(served):
    class CompanySignOn:
        def authenticate(self, token):
            return Principal(key_id="sso", actor="Ann", permissions=["read"]) if token == "from-sso" else None

    assert isinstance(_call(CompanySignOn(), "from-sso", ("list_policies", {}))[0], dict)
    assert "access denied" in _call(CompanySignOn(), "other", ("list_policies", {}))[0]


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


START = [sys.executable, "-c", "from certivyn.mcp_server.server import main; main()"]


def _env(**more):
    env = {k: v for k, v in os.environ.items() if not k.startswith("CERTIVYN_")}
    return {**env, "PYTHONPATH": str(ROOT), "FASTMCP_SHOW_SERVER_BANNER": "false", **more}


def test_over_http_the_key_must_come_from_the_caller(served, tmp_path):
    keys, made, _ = served
    port = _free_port()
    # CERTIVYN_KEY in the server's own environment must not let callers in over the network.
    env = _env(MCP_TRANSPORT="http", FASTMCP_PORT=str(port), FASTMCP_HOST="127.0.0.1", CERTIVYN_KEYS_FILE=str(keys.path),
               CERTIVYN_KEY=made["Reader"])
    server = subprocess.Popen(START, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(300):
            try:
                socket.create_connection(("127.0.0.1", port), 1).close()
                break
            except OSError:
                assert server.poll() is None, "the server stopped"
                time.sleep(0.1)

        async def ask(auth):
            async with Client(f"http://127.0.0.1:{port}/mcp", auth=auth) as c:
                return (await c.call_tool("list_policies", {})).structured_content

        assert asyncio.run(ask(made["Reader"]))["result"]
        for bad in (None, "cvn_wrong"):
            with pytest.raises(ToolError, match="access denied"):
                asyncio.run(ask(bad))
    finally:
        server.terminate()
        server.wait(20)


@pytest.mark.parametrize("env, message", [
    ({"MCP_TRANSPORT": "http", "CERTIVYN_STORE": "h.db"}, "not served over the network without keys"),
    ({"CERTIVYN_KEYS_FILE": "missing.json"}, "no key file"),
])
def test_the_server_refuses_to_start_unsafely(tmp_path, env, message):
    done = subprocess.run(START, env=_env(**env), cwd=tmp_path, capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
    assert done.returncode == 1 and message in done.stderr


def test_keys_alerts_and_export_from_the_command_line(tmp_path, capsys):
    file, db, out = str(tmp_path / "keys.json"), str(tmp_path / "h.db"), str(tmp_path / "audit.json")
    assert cli(["keys", "add", "--file", file, "--actor", "Ann", "--allow", "read", "review"]) == 0
    done = capsys.readouterr()
    token = done.out.strip()  # only the key on stdout; the explanation goes to stderr
    who = KeyFile(file).authenticate(token)
    assert who.actor == "Ann" and "cannot be shown again" in done.err
    assert cli(["keys", "add", "--file", file, "--actor", "Bot", "--allow", "save", "review"]) == 1
    assert cli(["keys", "list", "--file", file]) == 0 and token not in capsys.readouterr().out
    assert cli(["keys", "revoke", "--file", file, "--id", who.key_id]) == 0
    assert KeyFile(file).authenticate(token) is None

    policy = tmp_path / "mine.yaml"
    policy.write_text("policy_id: mine\nversion: 1\nrelease_gate: {max_ece: 0.10, near_limit: 0.8, unchecked_subgroups: allow}\n", encoding="utf-8")
    assert cli(["gate-release", "--pack", SCREENING_PACKS[1], "precise", "--policy", str(policy), "--store", db,
                "--recorded-by", "ci"]) == 0
    assert "alert (near limit): ece" in capsys.readouterr().err
    assert cli(["alerts", "--store", db]) == 0 and "1 alert(s)" in capsys.readouterr().out
    assert cli(["export-history", "--store", db, "--out", out]) == 0
    assert cli(["verify-history", "--export", out]) == 0
    data = json.loads((tmp_path / "audit.json").read_text(encoding="utf-8"))
    assert data["entries"][0]["recorded_by"] == "cli:ci"
    (tmp_path / "audit.json").write_text(json.dumps(data).replace("cli:ci", "cli:me"), encoding="utf-8")
    assert cli(["verify-history", "--export", out]) == 5
