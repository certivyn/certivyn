"""The memory: only sourced facts from trusted runs go in, only what is needed comes out, and forgetting really forgets."""

import json
import multiprocessing
import runpy
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from certivyn import gate_run, record_review
from certivyn.cli import main as cli
from certivyn.memory import MemoryRefused, MemoryStore, MemoryStoreError, load_memory_policy
from tests.conftest import ROOT

SOURCES = {"labs": "12 Mar 2026: eGFR 61 mL/min. Creatinine 1.3. Zebrafish allergy noted."}
GATE = {"policy_id": "g", "version": 1, "run_gate": {"issue_outcomes": {"quote_not_found": "refine"}, "unlisted_issue": "human_review"}}
KEEP = {"policy_id": "m", "version": 1, "retention_days": 30, "max_facts_per_read": 3}
WHY = {"reason": "Screening visit 2", "actor": "agent"}
START = datetime(2026, 12, 23, 9, tzinfo=timezone.utc)


class Clock:
    now = START

    def __call__(self):
        return self.now


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def memory(tmp_path, clock):
    with MemoryStore(tmp_path / "memory.db", KEEP, clock=clock) as m:
        yield m


def run(quote="eGFR 61 mL/min", record_id="SYN-1", **more):
    return {"record_id": record_id, "trajectory": [{"step_id": "d", "action_type": "decision", "effect": "decide", "label": "eligible",
                                                    "citation_spans": [{"text": quote, "source_id": "labs"}]}], **more}


def fact(key="egfr", value=61, quote="eGFR 61 mL/min", subject="SYN-1", **more):
    return {"subject_id": subject, "key": key, "value": value, "quotes": [{"source_id": "labs", "text": quote}], **more}


def save(m, *args, on=None, review=None, attempt=1, **kw):
    return m.save(fact(*args, **kw), run=on or run(), gate_policy=GATE, sources=SOURCES, recorded_by="agent", review=review, attempt=attempt)


def read(m, subject="SYN-1", **kw):
    return m.retrieve(subject, **{**WHY, **kw})


def nothing_happened(m, entries=0):
    return m.verify().ok and len(m.log()) == entries


# ---- what may go in ---------------------------------------------------------------------------------


def test_a_fact_keeps_its_exact_source_and_where_it_came_from(memory):
    saved = save(memory, confidence=0.9)
    assert (saved.value, saved.quotes[0].start, saved.memory_policy, saved.saved_by) == (61, 13, "m@1", "agent")
    assert SOURCES["labs"][saved.quotes[0].start:].startswith(saved.quotes[0].text)
    assert saved.decision_id == gate_run(run(), GATE, sources=SOURCES).decision_id and saved.expires_at == START + timedelta(days=30)
    assert read(memory).facts == [saved]


@pytest.mark.parametrize("change, message", [
    ({"quote": "eGFR 16 mL/min"}, "not word for word"), ({"quote": "egfr 61 mL/min"}, "not word for word"),
    ({"quote": "eGFR 61  mL/min"}, "not word for word"), ({"quote": "61"}, "at least 5 characters"), ({"quote": "      "}, "at least 5"),
    ({"quotes": []}, "quotes"), ({"quotes": [{"source_id": "notes", "text": "eGFR 61 mL/min"}]}, "source that was not given"),
    ({"quotes": [{"source_id": "labs", "text": "eGFR 61 mL/min"}, {"source_id": "labs", "text": "made up words"}]}, "quote 2"),
    ({"value": float("nan")}, "value"), ({"value": {"a": 1}}, "value"), ({"value": " "}, "value"), ({"key": "The eGFR"}, "key"),
    ({"derived_from": ["fact_nobody"]}, "not a current fact"), ({"replaces": "fact_nobody"}, "replaces"), ({"extra": 1}, "extra")])
def test_a_fact_without_a_good_source_is_refused_and_nothing_is_written(memory, change, message):
    bad = {**fact(quote=change.pop("quote", "eGFR 61 mL/min")), **change}
    with pytest.raises(MemoryRefused, match=message):
        memory.save(bad, run=run(), gate_policy=GATE, sources=SOURCES, recorded_by="agent")
    assert nothing_happened(memory)


def test_only_a_run_the_gate_allows_or_a_person_approved_may_save(memory):
    wrong = run("made up words")
    decision = gate_run(wrong, GATE, sources=SOURCES)
    assert decision.outcome == "refine"

    def review(outcome, of=decision):
        return record_review(of, outcome, "Ann", "Read the chart myself.")

    other = gate_run(run("other made up words"), GATE, sources=SOURCES)
    for given, message in ((None, "no person approved"), (review("reject"), "was reject"), (review("refine"), "was refine"),
                           (review("allow", other), "about another decision"), ({"review_id": "x"}, "not saved")):
        with pytest.raises(MemoryRefused, match=message):
            save(memory, on=wrong, review=given)
    with pytest.raises(MemoryRefused, match="another decision"):  # approved on the first try, used for the second
        save(memory, on=wrong, review=review("allow"), attempt=2)
    with pytest.raises(MemoryRefused, match="overruled"):
        save(memory, review=review("reject", gate_run(run(), GATE, sources=SOURCES)))
    assert nothing_happened(memory)
    approved = review("allow")
    assert save(memory, on=wrong, review=approved).review_id == approved.review_id


def test_a_fact_cannot_land_on_another_patient(memory):
    with pytest.raises(MemoryRefused, match="not about that subject"):
        save(memory, subject="SYN-2")
    about = run(record_id="visit-7", expected_facts={"patient_id": "SYN-2"})
    about["trajectory"][0]["facts"] = {"patient_id": "SYN-2"}
    assert save(memory, subject="SYN-2", on=about).record_id == "visit-7"
    assert read(memory).facts == [] and len(read(memory, "SYN-2").facts) == 1
    parent = read(memory, "SYN-2").facts[0].fact_id
    with pytest.raises(MemoryRefused, match="not a current fact about this subject"):
        save(memory, derived_from=[parent])


@pytest.mark.parametrize("broken", [None, "text", {}, {"trajectory": []}, {"record_id": "SYN-1", "expected_facts": 3}])
def test_a_run_that_cannot_be_read_is_refused(memory, broken):
    with pytest.raises(MemoryRefused, match="cannot be read"):
        memory.save(fact(), run=broken, gate_policy=GATE, sources=SOURCES, recorded_by="agent")


def test_a_supervised_run_can_save_as_the_guide_says(memory):
    pytest.importorskip("langgraph")
    from certivyn.orchestration import Supervisor

    with Supervisor(lambda request: {k: v for k, v in run("made up words").items() if k != "record_id"}, GATE) as supervisor:
        waiting = supervisor.start("SYN-1", {}, sources=SOURCES)
        done = supervisor.resume(waiting.thread_id, "allow", actor="Ann", reason="Read the chart myself.")
    last = done.attempts[-1]
    assert done.status == "approved" and last.attempt > 1
    saved = memory.save(fact(), run=last.run, attempt=last.attempt, review=last.review, gate_policy=GATE, sources=SOURCES, recorded_by="agent")
    assert saved.decision_id == last.decision.decision_id


# ---- what comes out ---------------------------------------------------------------------------------


def test_a_read_needs_a_subject_a_name_and_a_reason_and_is_limited(memory, clock):
    for n in range(5):
        clock.now = START + timedelta(minutes=n)
        save(memory, key=f"k{n}")
    found = read(memory)
    assert [f.key for f in found.facts] == ["k4", "k3", "k2"] and found.left_out == 2
    assert [f.key for f in read(memory, keys=["k0", "k9"]).facts] == ["k0"] and len(read(memory, limit=1).facts) == 1
    assert len(read(memory, limit=99).facts) == 3  # asking for more than the policy allows does not help
    assert read(memory, "SYN-9").facts == []
    before = len(memory.log())
    for bad in ({"subject": " "}, {"reason": "why"}, {"actor": ""}, {"limit": 0}):
        with pytest.raises(MemoryRefused):
            read(memory, **bad)
    assert len(memory.log()) == before


def test_a_replaced_fact_and_what_was_built_on_it_are_kept_but_not_returned(memory):
    old = save(memory)
    child = save(memory, "kidney_ok", True, derived_from=[old.fact_id])
    grandchild = save(memory, "may_enter", True, derived_from=[child.fact_id])
    with pytest.raises(MemoryRefused, match=old.fact_id):
        save(memory, value=62)
    with pytest.raises(MemoryRefused, match="built from"):
        save(memory, value=62, replaces=old.fact_id, derived_from=[child.fact_id])
    new = save(memory, value=62, replaces=old.fact_id)
    found = read(memory)
    assert [f.fact_id for f in found.facts] == [new.fact_id] and found.outdated == 3
    with pytest.raises(MemoryRefused, match="not a current fact"):
        save(memory, "another", derived_from=[child.fact_id])
    trail = memory.provenance(grandchild.fact_id, **WHY)
    assert [f.fact_id for f in trail.built_from] == [child.fact_id, old.fact_id] and trail.built_from[1].replaced_by == new.fact_id
    assert memory.verify().ok


def test_an_expired_fact_is_never_returned_and_a_child_never_outlives_its_parent(memory, clock, tmp_path):
    parent = save(memory, keep_days=2)
    child = save(memory, "kidney_ok", True, derived_from=[parent.fact_id])
    long = save(memory, "long", keep_days=9999)
    assert child.expires_at == parent.expires_at == START + timedelta(days=2) and long.expires_at == START + timedelta(days=30)
    clock.now = START + timedelta(days=2) - timedelta(microseconds=1)
    assert len(read(memory).facts) == 3
    clock.now = START + timedelta(days=2)
    found = read(memory)
    assert [f.key for f in found.facts] == ["long"] and found.expired == 2
    with pytest.raises(MemoryRefused, match="end date"):
        memory.provenance(parent.fact_id, **WHY)
    save(memory, value=59)  # an expired fact does not block a new one
    assert sorted(memory.purge(actor="Ann")) == sorted([parent.fact_id, child.fact_id])
    assert memory.purge(actor="Ann") == [] and memory.verify().ok and len(read(memory).facts) == 2


# ---- forgetting -------------------------------------------------------------------------------------


def everything_in(folder):
    return b"".join(p.read_bytes() for p in folder.iterdir())


def test_forgetting_spreads_and_leaves_no_trace_of_the_text(memory, tmp_path):
    secret = save(memory, "zebra_key", "Zebrafish", "Zebrafish allergy noted")
    child = save(memory, "zebra_child", "avoid zebrafish", "Zebrafish allergy", derived_from=[secret.fact_id])
    kept = save(memory)
    assert b"Zebrafish" in everything_in(tmp_path)
    with pytest.raises(MemoryRefused, match="repeats the fact"):
        memory.forget(secret.fact_id, reason="The zebrafish entry was wrong", actor="Ann")
    gone = memory.forget(secret.fact_id, reason="Entered for the wrong visit", actor="Ann")
    assert gone.fact_ids == [secret.fact_id, child.fact_id]
    left = everything_in(tmp_path).lower()
    assert b"zebra" not in left and b"egfr" in left
    assert [f.fact_id for f in read(memory).facts] == [kept.fact_id] and memory.verify().ok
    with pytest.raises(MemoryRefused, match="no fact"):
        memory.provenance(secret.fact_id, **WHY)
    assert [e.type for e in memory.log(fact_id=secret.fact_id)] == ["forget", "save"]  # what happened is still known


def test_many_forgotten_facts_leave_nothing_behind(tmp_path):
    big = {**KEEP, "max_facts_per_read": 1000}
    with MemoryStore(tmp_path / "memory.db", big) as m:
        for n in range(120):
            save(m, f"k{n}", f"Zebrafish {n} " + "x" * (n * 4))
        for f in read(m).facts[::2]:
            save(m, f.key, "Zebrafish again", replaces=f.fact_id)
        m.forget(subject_id="SYN-1", reason="Consent withdrawn", actor="Ann")
        assert m.verify().ok and m.verify().n_facts == 0
    assert b"Zebrafish" not in everything_in(tmp_path)


def test_forgetting_a_newer_fact_does_not_bring_the_old_one_back_and_says_it_is_there(memory):
    old = save(memory)
    new = save(memory, value=62, replaces=old.fact_id)
    gone = memory.forget(new.fact_id, reason="Entered for the wrong visit", actor="Ann")
    assert gone.older_versions_left == [old.fact_id]
    assert read(memory).facts == [] and read(memory).outdated == 1 and memory.verify().ok
    save(memory, value=63)


def test_forgetting_a_subject_leaves_others_alone(memory):
    save(memory)
    other = save(memory, subject="SYN-2", on=run(record_id="SYN-2"))
    memory.forget(subject_id="SYN-1", reason="Consent withdrawn", actor="Ann")
    assert read(memory).facts == [] and read(memory, "SYN-2").facts == [other]
    for bad in ({}, {"fact_id": other.fact_id, "subject_id": "SYN-2"}, {"subject_id": "SYN-1"}):
        with pytest.raises(MemoryRefused):
            memory.forget(reason="Consent withdrawn", actor="Ann", **bad)


# ---- the log and tampering --------------------------------------------------------------------------


def test_the_log_records_every_use_and_never_the_fact(memory):
    saved = save(memory, "zebra_key", "Zebrafish", "Zebrafish allergy noted")
    read(memory)
    memory.provenance(saved.fact_id, **WHY)
    memory.forget(saved.fact_id, reason="Entered for the wrong visit", actor="Ann")
    log = memory.log()
    assert [e.type for e in log] == ["forget", "provenance", "read", "save"]
    assert all(e.fact_ids == [saved.fact_id] and e.subject_id == "SYN-1" for e in log)
    assert "zebra" not in " ".join(e.model_dump_json() for e in log).lower()
    assert [e.actor for e in memory.log(actor="Ann")] == ["Ann"] and len(memory.log(type="read")) == 1


def test_a_read_that_cannot_be_logged_returns_nothing(memory, tmp_path):
    save(memory)
    with sqlite3.connect(tmp_path / "memory.db") as db:
        db.execute("CREATE TRIGGER full BEFORE INSERT ON log BEGIN SELECT RAISE(ABORT, 'disk full'); END")
    with pytest.raises(MemoryStoreError, match="nothing was done"):
        read(memory)
    with pytest.raises(MemoryStoreError):
        memory.forget(subject_id="SYN-1", reason="Consent withdrawn", actor="Ann")
    assert memory.verify().n_facts == 1


@pytest.mark.parametrize("sql", [
    "UPDATE facts SET body = replace(body, ':61', ':99')", "UPDATE facts SET subject_id = 'SYN-2'", "UPDATE facts SET key = 'other'",
    "UPDATE facts SET expires_at = '2099-01-01T00:00:00.000000+00:00'", "UPDATE facts SET salt = 'x'", "UPDATE facts SET log_seq = 2",
    "UPDATE facts SET replaced_by = 'fact_x'", "DELETE FROM facts", "UPDATE facts SET body = 'not json'",
    "UPDATE facts SET tenant_id = 'other-site'",
    "INSERT INTO facts SELECT 'fact_forged', tenant_id, subject_id, 'forged', body, salt, expires_at, NULL, log_seq FROM facts",
    "UPDATE log SET actor = 'someone else' WHERE seq = 1", "DELETE FROM log WHERE seq = 2", "UPDATE log SET body = 'x' WHERE seq = 1",
    "DELETE FROM head"])
def test_any_change_to_the_file_shows(memory, tmp_path, sql):
    save(memory)
    read(memory)
    assert memory.verify().ok
    with sqlite3.connect(tmp_path / "memory.db") as db:
        db.executescript("DROP TRIGGER log_no_update; DROP TRIGGER log_no_delete")
        db.execute(sql)
    check = memory.verify()
    assert not check.ok and check.problem


def test_a_changed_fact_is_never_returned(memory, tmp_path):
    save(memory)
    with sqlite3.connect(tmp_path / "memory.db") as db:
        db.execute("UPDATE facts SET body = replace(body, ':61', ':99')")
    with pytest.raises(MemoryStoreError, match="was changed"):
        read(memory)
    assert len(memory.log()) == 1


def test_a_saved_head_catches_a_rewritten_memory(memory, tmp_path):
    save(memory)
    head = memory.verify().head
    assert memory.verify(head).ok
    with MemoryStore(tmp_path / "other.db", KEEP) as other:
        save(other)
        assert other.verify().ok and not other.verify(head).ok


def test_the_log_refuses_careless_edits(memory, tmp_path):
    save(memory)
    with sqlite3.connect(tmp_path / "memory.db") as db:
        for sql in ("UPDATE log SET actor = 'x'", "DELETE FROM log"):
            with pytest.raises(sqlite3.IntegrityError, match="append-only"):
                db.execute(sql)


# ---- the file, the policy, the command line ---------------------------------------------------------


def _writer(path, name):
    with MemoryStore(path, KEEP) as m:
        for n in range(15):
            save(m, f"{name}-{n}")


def test_two_programs_can_use_one_memory(tmp_path):
    path = tmp_path / "memory.db"
    MemoryStore(path, KEEP).close()
    workers = [multiprocessing.get_context("spawn").Process(target=_writer, args=(path, n)) for n in ("a", "b")]
    [w.start() for w in workers]
    [w.join(60) for w in workers]
    with MemoryStore(path) as m:
        assert [w.exitcode for w in workers] == [0, 0] and m.verify().ok and m.verify().n_facts == 30


def test_other_files_are_not_opened_as_a_memory(tmp_path):
    (tmp_path / "notes.txt").write_text("not a database, but long enough to look at" * 50, encoding="utf-8")
    with sqlite3.connect(tmp_path / "other.db") as db:
        db.execute("CREATE TABLE t (x)")
    for name in ("notes.txt", "other.db"):
        with pytest.raises(MemoryStoreError):
            MemoryStore(tmp_path / name, KEEP)
    with pytest.raises(MemoryStoreError, match="no memory"):
        MemoryStore(tmp_path / "missing.db", KEEP, must_exist=True)
    assert not (tmp_path / "missing.db").exists()


def test_how_long_to_keep_facts_has_no_default(tmp_path):
    with pytest.raises(ValueError, match="retention_days"):
        load_memory_policy({"policy_id": "m", "version": 1})
    with pytest.raises(ValueError, match="cannot read"):
        load_memory_policy(tmp_path / "missing.yaml")
    with MemoryStore(tmp_path / "memory.db") as m, pytest.raises(MemoryRefused, match="needs a memory policy"):
        save(m)


def test_the_command_line_from_save_to_forget(tmp_path, capsys):
    for name, content in (("fact.json", json.dumps(fact())), ("run.json", json.dumps(run())), ("labs.txt", SOURCES["labs"]),
                          ("gate.yaml", json.dumps(GATE)), ("keep.yaml", json.dumps(KEEP))):
        (tmp_path / name).write_text(content, encoding="utf-8")

    def go(action, *more, policy=False, who=True):
        args = ["memory", action, "--store", str(tmp_path / "memory.db"), *more]
        code = cli(args + (["--memory-policy", str(tmp_path / "keep.yaml")] if policy else []) + (["--actor", "Ann"] if who else []))
        out = capsys.readouterr()
        return code, out.out, out.err

    assert go("verify", who=False)[0] == 1  # there is no memory yet, and looking must not make one
    saving = ["--fact", str(tmp_path / "fact.json"), "--run", str(tmp_path / "run.json"), "--policy", str(tmp_path / "gate.yaml"),
              "--source", f"labs={tmp_path / 'labs.txt'}"]
    code, out, _ = go("save", *saving, policy=True)
    saved = json.loads(out)
    assert code == 0 and saved["saved_by"] == "cli:Ann"
    code, _, err = go("save", *saving, policy=True)
    assert code == 1 and "already a fact with this key" in err
    code, out, _ = go("read", "--subject", "SYN-1", "--key", "egfr", "--reason", "Screening visit 2", policy=True)
    assert code == 0 and json.loads(out)["facts"][0]["value"] == 61
    assert go("read", "--subject", "SYN-1", "--reason", "short", policy=True)[0] == 1
    assert go("provenance", "--fact-id", saved["fact_id"], "--reason", "Audit of visit 2")[0] == 0
    assert "0 expired" in go("purge")[1]
    assert go("forget", "--fact-id", saved["fact_id"], "--reason", "Entered for the wrong visit")[0] == 0
    code, out, _ = go("log", who=False)
    assert code == 0 and [json.loads(line)["type"] for line in out.splitlines()] == ["forget", "provenance", "read", "save"]
    assert "intact: 0 fact(s), 4 log entries" in go("verify", who=False)[1]
    with sqlite3.connect(tmp_path / "memory.db") as db:
        db.executescript("DROP TRIGGER log_no_update; UPDATE log SET actor = 'x' WHERE seq = 1")
    code, out, _ = go("verify", who=False)
    assert code == 5 and "PROBLEM" in out


def test_the_example_runs_as_it_is(capsys):
    runpy.run_path(str(ROOT / "examples" / "memory.py"), run_name="__main__")
    out = capsys.readouterr().out
    assert "{'egfr': 58} (2 outdated)" in out and "2 facts removed; the newer one is still here: True" in out and "intact: True" in out


def test_one_sites_purge_and_forget_leave_the_other_site_alone(tmp_path, clock):
    path = tmp_path / "m.db"
    with MemoryStore(path, KEEP, tenant_id="a", clock=clock) as a, MemoryStore(path, KEEP, tenant_id="b", clock=clock) as b:
        first, second = save(a), save(b)
        for act in (lambda: b.forget(first.fact_id, reason="Not my site at all", actor="Ben"), lambda: b.provenance(first.fact_id, **WHY)):
            with pytest.raises(MemoryRefused, match="no fact"):
                act()
        clock.now = START + timedelta(days=31)
        assert b.purge(actor="Ben") == [second.fact_id]
        assert a.verify().ok and a.purge(actor="Ann") == [first.fact_id]
