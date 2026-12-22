"""Command line: every command, its exit codes and its append-only log."""

import json
import sqlite3

import pytest

from certivyn import ResultStore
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


def test_run_history_from_the_command_line(tmp_path, agent_runs, capsys):
    db, out = str(tmp_path / "h.db"), tmp_path / "d.json"
    for run, code in (("template", 3), ("precise", 4)):
        assert main(["gate-release", "--pack", SCREENING_PACKS[1], run, "--policy", SCREENER, "--subject", run,
                     "--out", str(out), "--store", db, "--project", "t2d", "--recorded-by", "ci"]) == code
    assert main(["review", str(out), "--outcome", "allow", "--actor", "Ann Reviewer",
                 "--reason", "Small groups looked at by hand.", "--store", db]) == 0
    capsys.readouterr()
    assert main(["history", "--store", db, "--project", "t2d"]) == 0
    text = capsys.readouterr().out
    assert "2 decision(s): 0 allow, 1 refine, 1 human review" in text and "allow by Ann Reviewer" in text
    assert main(["compare", "template", "precise", "--store", db]) == 0
    assert "| gap.fnr.obesity_flag | 0.897" in capsys.readouterr().out
    assert main(["trend", "fnr", "--store", db, "--json"]) == 0
    assert len(json.loads(capsys.readouterr().out)["points"]) == 2
    runs, source = _runs_file(tmp_path, agent_runs, "planted_faults")
    assert main(["gate-runs", str(runs), "--policy", AGENT, "--source", source, "--out", str(out), "--store", db,
                 "--recorded-by", "ci"]) == 4
    assert main(["verify-history", "--store", db]) == 0
    head = next(x for x in capsys.readouterr().out.splitlines() if x.startswith("Head: ")).split()[1]
    assert head.startswith("503:") and main(["verify-history", "--store", db, "--expect-head", head]) == 0

    edit = sqlite3.connect(db)
    edit.execute("DROP TRIGGER entries_no_update")
    edit.execute("UPDATE entries SET body = replace(body, 'refine', 'allow') WHERE seq = 1")
    edit.commit()
    edit.close()
    capsys.readouterr()
    assert main(["verify-history", "--store", db]) == 5
    assert "entry 1 was changed" in capsys.readouterr().out


def test_a_decision_that_cannot_be_recorded_is_not_printed(tmp_path, capsys):
    bad = tmp_path / "notes.txt"
    bad.write_text("not a history " * 100, encoding="utf-8")
    assert main(["gate-release", "--pack", SCREENING_PACKS[1], "precise", "--policy", SCREENER, "--store", str(bad),
                 "--recorded-by", "ci"]) == 1
    done = capsys.readouterr()
    assert done.out == "" and "cannot open" in done.err


def test_reading_a_missing_history_fails_and_creates_nothing(tmp_path, capsys):
    assert main(["history", "--store", str(tmp_path / "typo.db")]) == 1
    assert "no history" in capsys.readouterr().err and not (tmp_path / "typo.db").exists()


def test_old_logs_import_and_reviews_are_never_lost(tmp_path, capsys):
    out, log, db = tmp_path / "d.json", tmp_path / "gate.log.jsonl", str(tmp_path / "h.db")
    main(["gate-release", "--pack", SCREENING_PACKS[1], "template", "--policy", SCREENER, "--out", str(out), "--log", str(log)])
    assert main(["import-log", str(log), "--store", db]) == 0
    assert "1 entries added, 0 already there" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        main(["review", str(out), "--outcome", "reject", "--actor", "Ann", "--reason", "Not good enough."])


def test_saving_needs_a_name_and_never_takes_the_login_name(tmp_path, monkeypatch, capsys):
    for var in ("LOGNAME", "USER", "LNAME", "USERNAME"):
        monkeypatch.setenv(var, "secret-login")
    db, out = tmp_path / "h.db", tmp_path / "d.json"
    gate = ["gate-release", "--pack", SCREENING_PACKS[1], "template", "--policy", SCREENER, "--out", str(out)]
    for extra in ([], ["--recorded-by", " "]):
        with pytest.raises(SystemExit):
            main([*gate, "--store", str(db), *extra])
        assert "needs --recorded-by" in capsys.readouterr().err
    assert not db.exists() and not out.exists()  # refused before anything was done
    assert main(gate) == 3  # no name needed when nothing is saved
    assert main([*gate, "--store", str(db), "--recorded-by", "nightly job"]) == 3
    assert main(["review", str(out), "--outcome", "reject", "--actor", "Ann", "--reason", "Not good enough.", "--store", str(db)]) == 0
    with ResultStore(db, read_only=True) as store:
        assert [e.recorded_by for e in store.entries()] == ["cli:nightly job", "cli:Ann"]
    assert b"secret-login" not in db.read_bytes()


def test_critique_from_the_command_line(tmp_path, agent_runs, capsys):
    runs, source = _runs_file(tmp_path, agent_runs, "planted_faults")
    assert main(["critique", str(runs), "--policy", AGENT, "--source", source]) == 0
    done = capsys.readouterr()
    reports = [json.loads(x) for x in done.out.splitlines()]
    assert len(reports) == 500 and sum(bool(r["findings"]) for r in reports) == 85
    assert "85 of 500 run(s) have something to fix" in done.err
    assert main(["critique", str(runs), "--policy", AGENT, "--source", source, "--explain"]) == 0
    text = capsys.readouterr().out
    assert text.count("## What to fix") == 85 and "a person" in text and "the agent" in text


def test_critique_of_unreadable_runs_has_no_findings(tmp_path, capsys):
    path = tmp_path / "bad.jsonl"
    path.write_text('{"record_id": "X"}\n[1]\n"text"\n', encoding="utf-8")
    assert main(["critique", str(path), "--policy", AGENT]) == 0
    assert all(json.loads(x)["findings"] == [] for x in capsys.readouterr().out.splitlines())
