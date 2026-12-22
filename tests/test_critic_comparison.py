"""The critic comparison, run end to end with a fake model. No key, no network, no cost."""

import itertools
import json
import re
import sys
from datetime import datetime
from types import SimpleNamespace

import pytest

from tests.conftest import ROOT

pytest.importorskip("langgraph")
FOLDER = ROOT / "experiments" / "critic_comparison"
sys.path.insert(0, str(FOLDER))
import agent as agent_module  # noqa: E402
import analysis  # noqa: E402
import run as run_module  # noqa: E402
from cases import CRITERIA, SECTIONS, make_case, make_cases  # noqa: E402


class Block(SimpleNamespace):
    def model_dump(self, **_):
        return dict(vars(self))


class FakeAPI:
    """Stands in for the Anthropic client. `quality(case_id, attempt_text)` says whether this try quotes correctly."""

    def __init__(self, quality, tokens=(3000, 400), model=agent_module.MODEL, fail_at=None):
        self.quality, self.tokens, self.model, self.fail_at = quality, tokens, model, fail_at
        self.calls, self.requests, self.ids = 0, [], itertools.count()
        self.messages = self

    def create(self, **request):
        self.calls += 1
        self.requests.append(json.loads(json.dumps(request)))
        if self.fail_at and self.calls >= self.fail_at:
            raise ConnectionError("secret detail that must not be shown")
        first = request["messages"][0]["content"]
        case_id = re.search(r"patient ([PF]-\d+)", first).group(1)
        case = make_case(case_id, run_module.SEED)
        turn = len(request["messages"])
        if turn == 1:
            uses = [(f"read_{n}", {}) for n in ("protocol", *SECTIONS)]
        elif turn == 3:
            good = self.quality(case_id, first)
            uses = [("record_criterion", {"criterion_id": c, "is_true": case.answers[c], "record_part": "visit",
                                          "record_quote": case.sources["visit"].splitlines()[0] + "\n",
                                          "protocol_quote": "Exclusion criteria" if good or c != "e2" else "Exclusion rules"}) for c in CRITERIA]
        else:
            uses = [("submit_decision", {"decision": case.label, **case.task})]
        return SimpleNamespace(model=self.model, usage=SimpleNamespace(input_tokens=self.tokens[0], output_tokens=self.tokens[1]),
                               content=[Block(type="tool_use", id=f"t{next(self.ids)}", name=n, input=i) for n, i in uses])


def helped(case_id, text):
    """The first try fails for even cases. A plain retry fixes one in three of them; the report fixes them all."""
    n = int(case_id[2:])
    return n % 2 == 1 or "Report on your previous attempt" in text or ("sent back" in text and n % 6 == 0)


def go(step, tmp_path, api=None, **kw):
    return run_module.main([step, "--workers", "2"], client=api, results=tmp_path, **kw)


def test_the_whole_comparison_with_a_fake_model(tmp_path, capsys):
    assert go("pilot", tmp_path, FakeAPI(helped)) == 0
    assert "10 of 20 pilot cases were sent back" in capsys.readouterr().out
    assert go("report", tmp_path) == 1 and go("full", tmp_path, FakeAPI(helped)) == 1  # not before the plan is fixed
    assert go("plan", tmp_path) == 0 and json.loads((tmp_path / "plan.json").read_text(encoding="utf-8"))["cases"] == 200
    assert go("plan", tmp_path) == 1 and go("pilot", tmp_path, FakeAPI(helped)) == 1  # fixed once
    capsys.readouterr()
    assert go("full", tmp_path, FakeAPI(helped)) == 0
    shown = capsys.readouterr().out.lower()
    assert not [w for w in ("critic", "plain", "allowed", "sent back") if w in shown]  # progress never shows results
    assert go("report", tmp_path) == 0
    found = json.loads((tmp_path / "report.json").read_text(encoding="utf-8"))
    assert (found["verdict"], found["sent_back"], found["issues_fixed"]["critic"], found["issues_fixed"]["plain"]) == ("helps", 100, 100, 33)
    assert found["issues_at_first"] == {"issue:quote_not_found": 100} and found["answers_correct"]["difference"] == 0
    first = (tmp_path / "report.md").read_bytes()
    assert go("report", tmp_path) == 0 and (tmp_path / "report.md").read_bytes() == first


def test_when_the_report_makes_no_difference_nothing_is_claimed(tmp_path):
    def same(case_id, text):
        return int(case_id[2:]) % 2 == 1 or ("sent back" in text and int(case_id[2:]) % 4 == 0)

    for step in ("pilot", "plan", "full", "report"):
        assert go(step, tmp_path, FakeAPI(same)) == 0
    assert json.loads((tmp_path / "report.json").read_text(encoding="utf-8"))["verdict"] == "no clear difference"


def test_too_easy_a_task_stops_the_comparison(tmp_path, capsys):
    assert go("pilot", tmp_path, FakeAPI(lambda *_: True)) == 1
    assert "too easy" in capsys.readouterr().err and go("plan", tmp_path) == 1 and not (tmp_path / "plan.json").exists()


def test_the_money_limit_holds_and_the_run_continues(tmp_path, monkeypatch, capsys):
    api = FakeAPI(helped)
    monkeypatch.setitem(run_module.LIMITS, "pilot", 0.03)
    assert go("pilot", tmp_path, api) == 1 and "limit" in capsys.readouterr().err
    costs = [json.loads(x)["usd"] for x in (tmp_path / "pilot_cost.jsonl").read_text(encoding="utf-8").splitlines()]
    assert 0 < sum(costs) <= 0.03 and len(costs) == api.calls
    kept = len(run_module.read_rows(tmp_path / "pilot.jsonl"))
    assert 0 < kept < 20
    # Running it again may fit in a few small calls, but what was spent is remembered: the total never passes the limit.
    assert go("pilot", tmp_path, api) == 1
    costs = [json.loads(x)["usd"] for x in (tmp_path / "pilot_cost.jsonl").read_text(encoding="utf-8").splitlines()]
    assert sum(costs) <= 0.03 and len(costs) == api.calls
    monkeypatch.setitem(run_module.LIMITS, "pilot", 0.50)
    assert go("pilot", tmp_path, api) == 0
    rows = run_module.read_rows(tmp_path / "pilot.jsonl")
    assert len(rows) == 20 and len({r["case_id"] for r in rows}) == 20


@pytest.mark.parametrize("api, message", [(FakeAPI(helped, fail_at=30), "ConnectionError"), (FakeAPI(helped, model="other"), "but got other")])
def test_api_trouble_stops_the_run_and_is_never_scored_as_a_bad_answer(tmp_path, capsys, api, message):
    assert go("pilot", tmp_path, api) == 1
    err = capsys.readouterr().err
    assert message in err and "secret detail" not in err
    for r in run_module.read_rows(tmp_path / "pilot.jsonl"):
        assert r["first"]["label"] is not None


def test_both_groups_start_from_the_same_try_and_differ_only_by_the_report():
    api, case = FakeAPI(lambda case_id, text: False), make_cases("full", 3, run_module.SEED)[2]
    model = agent_module.Model(api, 5, ROOT / "never-written.jsonl")
    model.ledger = SimpleNamespace(open=lambda *a, **k: open(__import__("os").devnull, "w"))
    row = run_module.run_case(case, model)
    assert [a["outcome"] for a in row["plain"]["attempts"]] == [a["outcome"] for a in row["critic"]["attempts"]] == ["refine", "refine", "human_review"]
    starts = [r["messages"][0]["content"] for r in api.requests if len(r["messages"]) == 1]
    assert len(starts) == 5  # one shared first try and two retries in each group
    with_report = [s for s in starts if "Report on your previous attempt" in s]
    plain = [s for s in starts[1:] if "Report on your previous attempt" not in s]
    assert len(with_report) == len(plain) == 2
    assert [s.split("\n\nReport on your previous attempt:")[0] for s in with_report] == plain
    assert "Steps: criterion-e2" in with_report[0]


def test_a_report_never_contains_anything_the_agent_had_to_find():
    """The worst agent possible: every issue at once. Its report may repeat only what the task already said."""
    for case in make_cases("full", 40, run_module.SEED):
        bad = {"trajectory": [
            {"step_id": "criterion-i1", "action_type": "tool_call", "tool_name": "record_criterion", "effect": "none", "error": "invalid arguments",
             "citation_spans": [{"text": "made up", "source_id": "labs"}, {"text": "x", "source_id": "nowhere"}]},
            {"step_id": "decision", "action_type": "decision", "tool_name": "submit_decision", "effect": "decide", "label": "eligible",
             "facts": {"patient_id": "WRONG", "protocol_id": "WRONG"}}]}
        texts = []

        def agent(request, bad=bad, case=case, texts=texts):
            if request.report:
                texts.append(agent_module.retry_message(case, request).split("Report on your previous attempt:")[1])
            return bad

        run_module.Supervisor(agent, run_module.POLICY).start(case.case_id, case.task, expected_facts=case.task, sources=case.sources)
        assert len(texts) == 2
        text = texts[0].replace(case.case_id, "").replace(case.screening_date, "").replace(case.trial_id, "")
        assert "WRONG" in text and case.label + " " not in text.replace("eligible", "")
        assert not set(re.findall(r"\d+(?:\.\d+)?", text)) - {"1", "2"}  # "2 quote(s)" is a count, not a value
    assert set(run_module.POLICY.run_gate.check_settings) == {"required_before"}


def test_every_rule_the_gate_checks_is_in_the_instructions():
    needed = {r["tool_name"] for rule in run_module.POLICY.run_gate.check_settings["required_before"] for r in rule["requires"]}
    assert needed == {t["name"] for t in agent_module.TOOLS} - {"submit_decision"}
    for words in ("Read the protocol and all four parts", "word for word", "before you decide", "repeating the patient ID, protocol ID and screening date"):
        assert words in agent_module.SYSTEM


def _date(text):
    return datetime.strptime(text, "%d %b %Y").date()


def _months_ago(d, months):
    y, m = divmod(d.year * 12 + d.month - 1 - months, 12)
    return d.replace(year=y, month=m + 1, day=min(d.day, 28))


def answers_from_the_text(case):
    """Work the answers out again from the text alone, without the numbers that generated it."""
    p, s = case.sources["protocol"], case.sources
    find = lambda pattern, text: re.search(pattern, text, re.S).groups()  # noqa: E731
    today = datetime.fromisoformat(case.screening_date).date()
    born = _date(find(r"Date of birth: (.+?)\.", s["visit"])[0])
    age = today.year - born.year - ((today.month, today.day) < (born.month, born.day))
    lo, hi = map(int, find(r"Age (\d+) to (\d+)", p))
    a, b = map(float, find(r"between ([\d.]+)% and ([\d.]+)%", p))

    def latest(name):
        rows = {x[0]: float(re.match(r"[\d.]+", x[2]).group()) for x in (r.split(" | ") for r in s["labs"].splitlines()[1:]) if x[1] == name}
        for wrong in re.findall(rf"The {name} result of (.+?) was reported in error", s["labs"]):
            del rows[wrong]
        return rows[max(rows, key=_date)]

    height, weight = map(float, find(r"Height (\d+) cm; weight ([\d.]+) kg", s["visit"]))
    allergy = find(r"hypersensitivity to (.+?),", p)[0]
    return {
        "i1": lo <= age <= hi,
        "i2": _date(find(r"diagnosed on (.+?) in clinic", s["history"])[0]) <= _months_ago(today, int(find(r"at least (\d+) months", p)[0])),
        "i3": latest("eGFR") >= int(find(r"at least (\d+) mL", p)[0]), "i4": a <= latest("HbA1c") <= b,
        "e1": _date(find(r"on (\d\d \w{3} \d{4}), treated", s["history"])[0]) > _months_ago(today, int(find(r"within the (\d+) months", p)[0])),
        "e2": (today - _date(find(r"last dose taken (.+?)\.", s["medications"])[0])).days <= int(find(r"within the (\d+) days", p)[0]),
        "e3": weight / (height / 100) ** 2 >= float(find(r"\(BMI\) of ([\d.]+)", p)[0]),
        "e4": f"swelling with {allergy}" in s["history"]}


def test_every_right_answer_agrees_with_the_text():
    cases = make_cases("full", 400, run_module.SEED) + make_cases("pilot", 20, run_module.SEED)
    for case in cases:
        got = answers_from_the_text(case)
        assert got == case.answers, case.case_id
        ok = all(got[c] for c in CRITERIA if c[0] == "i") and not any(got[c] for c in CRITERIA if c[0] == "e")
        assert case.label == ("eligible" if ok else "ineligible")
    assert 160 < sum(c.label == "eligible" for c in cases[:400]) < 240
    assert {c for x in cases for c in CRITERIA if x.answers[c] != (c[0] == "i")} == set(CRITERIA)


def test_a_changed_results_file_or_rule_is_found(tmp_path, monkeypatch, capsys):
    for step in ("pilot", "plan", "full"):
        assert go(step, tmp_path, FakeAPI(helped)) == 0
    path = tmp_path / "full.jsonl"
    rows, real = run_module.read_rows(path), path.read_text(encoding="utf-8")
    k = next(i for i, r in enumerate(rows) if "critic" in r)

    def save(change):
        copy = json.loads(json.dumps(rows))
        change(copy)
        path.write_text("\n".join(json.dumps(r) for r in copy) + "\n", encoding="utf-8")
        return go("report", tmp_path)

    def last(r, **new):
        r["critic"]["attempts"][-1].update(new)

    assert save(lambda c: c.pop()) == 1 and "planned cases" in capsys.readouterr().err
    assert save(lambda c: c[k].update(gold="eligible" if c[k]["gold"] == "ineligible" else "ineligible")) == 1
    assert save(lambda c: last(c[k], label="other")) == 1 and save(lambda c: last(c[k], outcome="refine")) == 1
    assert save(lambda c: c[k]["plain"].update(status="allowed" if c[k]["plain"]["status"] != "allowed" else "rejected")) == 1
    assert save(lambda c: c.__setitem__(0, c[1])) == 1
    path.write_text(real, encoding="utf-8")
    assert go("report", tmp_path) == 0
    monkeypatch.setattr(run_module, "frozen_files", lambda: {"PROTOCOL.md": "changed"})
    assert go("report", tmp_path) == 1 and "PROTOCOL.md" in capsys.readouterr().err


def test_the_key_is_read_from_the_named_file_only_and_never_shown(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    env = tmp_path / ".env"
    env.write_text("OTHER=1\nexport ANTHROPIC_API_KEY = 'abc-123'\n", encoding="utf-8")
    assert run_module._key(env) == "abc-123"
    env.write_text("OTHER=very-private\n", encoding="utf-8")
    for bad in (env, tmp_path / "none", None):
        with pytest.raises(agent_module.StopRun) as err:
            run_module._key(bad)
        assert "very-private" not in str(err.value)


@pytest.mark.parametrize("a, b, p", [(0, 0, 1.0), (5, 0, 0.0625), (6, 0, 0.03125), (10, 2, 0.038574), (7, 7, 1.0), (15, 5, 0.041389)])
def test_the_paired_test_gives_known_values(a, b, p):
    assert analysis.mcnemar_exact(a, b) == pytest.approx(p, abs=1e-6) == analysis.mcnemar_exact(b, a)


def test_the_interval_and_the_number_of_cases():
    diff, low, high = analysis.paired_difference(30, 10, 100)
    # By hand: 20/102 plus or minus 1.96 * sqrt(41 - 400/102) / 102
    assert diff == 0.2 and low == pytest.approx(0.0791, abs=1e-3) and high == pytest.approx(0.3131, abs=1e-3)
    assert [analysis.cases_needed(k, 20) for k in (5, 8, 10, 20)] == [400, 250, 200, 100]
    with pytest.raises(ValueError, match="too easy"):
        analysis.cases_needed(4, 20)


def test_more_fixes_with_worse_answers_is_not_called_a_success():
    def row(i):
        return {"case_id": str(i), "gold": "eligible", "first": {"outcome": "refine", "label": "eligible", "rules": []},
                "plain": {"status": "waiting_for_person", "attempts": [{"label": "eligible"}]},
                "critic": {"status": "allowed", "attempts": [{"label": "eligible" if i > 10 else "ineligible"}]}}

    assert analysis.analyse([row(i) for i in range(1, 101)], 100)["verdict"] == "fixes issues but fails the safety check"
