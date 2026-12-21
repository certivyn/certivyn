"""Command line: every command, its exit codes and its append-only log."""

import json

from certivyn.cli import main
from tests.conftest import AGENT, SCREENER, SCREENING_PACKS, TRAJECTORY_PACK


def _runs_file(tmp_path, agent_runs, name):
    runs, sources = agent_runs[f"{TRAJECTORY_PACK}/{name}"]
    path = tmp_path / f"{name}.jsonl"
    path.write_text("\n".join(json.dumps(r) for r in runs) + "\n", encoding="utf-8")
    src = tmp_path / "protocol.txt"
    (sid, text), = sources.items()
    src.write_text(text, encoding="utf-8")
    return path, f"{sid}={src}"


def test_policies_and_validate(tmp_path, capsys):
    assert main(["policies"]) == 0
    assert AGENT in capsys.readouterr().out
    bad = tmp_path / "bad.yaml"
    bad.write_text("policy_id: x\nversion: 1\nrun_gate: {issue_outcomes: {missing_chek: refine}}\n", encoding="utf-8")
    assert main(["validate-policy", str(bad)]) == 2
    assert "missing_chek" in capsys.readouterr().out


def test_gate_runs_writes_decisions_and_logs(tmp_path, agent_runs, capsys):
    runs, source = _runs_file(tmp_path, agent_runs, "planted_faults")
    out, log = tmp_path / "decisions.jsonl", tmp_path / "gate.log.jsonl"
    code = main(["gate-runs", str(runs), "--policy", AGENT, "--source", source, "--out", str(out), "--log", str(log)])
    assert code == 4  # the worst outcome: human review
    lines = out.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 500 and "500 run(s): 415 allow, 50 refine, 35 human review" in capsys.readouterr().err
    entries = [json.loads(x) for x in log.read_text(encoding="utf-8").splitlines()]
    assert len(entries) == 500 and entries[0]["type"] == "decision" and entries[0]["logged_at"]
    main(["gate-runs", str(runs), "--policy", AGENT, "--source", source, "--out", str(out), "--log", str(log)])
    assert len(log.read_text(encoding="utf-8").splitlines()) == 1000  # appended, never rewritten


def test_clean_runs_exit_zero(tmp_path, agent_runs):
    runs, source = _runs_file(tmp_path, agent_runs, "clean")
    assert main(["gate-runs", str(runs), "--policy", AGENT, "--source", source, "--out", str(tmp_path / "o.jsonl")]) == 0


def test_gate_release_explain_and_review(tmp_path, capsys):
    out = tmp_path / "release.json"
    code = main(["gate-release", "--pack", SCREENING_PACKS[1], "template", "--policy", SCREENER,
                 "--subject", "t2d-template", "--out", str(out)])
    assert code == 3 and capsys.readouterr().out.strip() == "refine"
    assert main(["explain", str(out)]) == 0
    assert "Not ready" in capsys.readouterr().out
    log = tmp_path / "review.log.jsonl"
    assert main(["review", str(out), "--outcome", "reject", "--actor", "Emmanuel Fle Chea",
                 "--reason", "Misses eligible patients with obesity.", "--log", str(log)]) == 0
    entry = json.loads(log.read_text(encoding="utf-8"))
    assert entry["type"] == "review" and entry["record"]["actor"] == "Emmanuel Fle Chea"


def test_a_saved_report_can_be_gated(tmp_path, reports):
    path = tmp_path / "report.json"
    path.write_text(json.dumps(reports[(SCREENING_PACKS[0], "precise")]), encoding="utf-8")
    assert main(["gate-release", "--report", str(path), "--policy", SCREENER, "--out", str(tmp_path / "d.json")]) == 4
