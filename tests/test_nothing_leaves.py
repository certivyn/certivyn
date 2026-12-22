"""Nothing leaves the machine (success criterion 9): no network calls, keys or model clients in the core."""

import ast
import socket
from pathlib import Path

import certivyn
from certivyn import ResultStore, compare_runs, gate_release, gate_runs, get_metric_trend, list_runs
from tests.conftest import AGENT, SCREENER, TRAJECTORY_PACK, example

CORE = Path(certivyn.__file__).resolve().parent
NETWORK_MODULES = {"socket", "http", "urllib", "requests", "httpx", "aiohttp", "anthropic", "openai", "smtplib"}
_real_connect = socket.socket.connect


def _local_only(sock, address, *args, **kwargs):
    host = address[0] if isinstance(address, tuple) else address
    if host in {"127.0.0.1", "::1", "localhost"}:
        return _real_connect(sock, address, *args, **kwargs)
    raise AssertionError(f"Certivyn tried to open a network connection to {address!r}")


def test_gating_and_history_open_no_network_connections(monkeypatch, tmp_path, reports, agent_runs):
    monkeypatch.setattr(socket.socket, "connect", _local_only)
    runs, sources = agent_runs[f"{TRAJECTORY_PACK}/planted_faults"]
    gate_runs(runs, example(AGENT), sources=sources)
    for report in reports.values():
        gate_release(report, example(SCREENER))
    with ResultStore(tmp_path / "h.db") as store:
        for (_, run), report in reports.items():
            store.record_decision(gate_release(report, example(SCREENER), subject_id=run), report)
        list_runs(store)
        compare_runs(store, 1, 2)
        get_metric_trend(store, "fnr")
        assert store.verify().ok


def test_the_core_imports_no_network_or_model_library():
    for path in CORE.rglob("*.py"):
        if "mcp_server" in path.parts:
            continue  # FastMCP serves MCP; it is only loaded when the server is started
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            names = [a.name for a in node.names] if isinstance(node, ast.Import) else \
                [node.module or ""] if isinstance(node, ast.ImportFrom) else []
            for name in names:
                assert name.split(".")[0] not in NETWORK_MODULES, (path.name, name)


def test_no_keys_or_secrets_in_the_code():
    for path in CORE.rglob("*"):
        if path.suffix in {".py", ".yaml"}:
            text = path.read_text(encoding="utf-8")
            for marker in ("sk-ant", "API_KEY", "os.environ['ANTHROPIC", "getenv(\"ANTHROPIC"):
                assert marker not in text, (path.name, marker)
