"""History results in plain words, for the command line."""

from __future__ import annotations

from typing import Optional

from certivyn.schemas.history import AlertList, HistoryCheck, Measurement, MetricTrend, RunComparison, RunList

WORDS = {"better": "better", "worse": "worse", "same": "the same", "unclear": "not clearly different",
         "only_in_first": "only in the first", "only_in_second": "only in the second"}


def _num(m: Optional[Measurement]) -> str:
    if m is None:
        return "-"
    if m.value is None:
        return "not measurable"
    text = str(int(m.value)) if float(m.value).is_integer() and m.low is None and m.denominator is None \
        else f"{m.value:.3f}"
    return text if m.low is None or m.high is None else f"{text} ({m.low:.3f} to {m.high:.3f})"


def _outcome(value: Optional[str]) -> str:
    return "-" if value is None else value.replace("_", " ")


def explain_runs(found: RunList) -> str:
    c = found.outcomes
    lines = [f"{found.total} decision(s): {c['allow']} allow, {c['refine']} refine, {c['human_review']} human review"]
    if found.runs:
        lines += ["", "| Entry | Recorded (UTC) | Kind | Subject | Outcome | Latest review |",
                  "| --- | --- | --- | --- | --- | --- |"]
    for r in found.runs:
        review = f"{r.review_outcome} by {r.review_actor}" if r.review_outcome else ""
        lines.append(f"| {r.seq} | {r.recorded_at[:19].replace('T', ' ')} | {r.kind} | {r.subject_id} | "
                     f"{_outcome(r.outcome)} | {review} |")
    if len(found.runs) < found.total:
        lines += ["", f"Showing the newest {len(found.runs)}. Use --limit for more."]
    return "\n".join(lines)


def explain_comparison(c: RunComparison) -> str:
    lines = [f"## Entry {c.first.seq} (`{c.first.subject_id}`) and entry {c.second.seq} (`{c.second.subject_id}`)", "",
             f"Outcome: {_outcome(c.first.outcome)}, then {_outcome(c.second.outcome)}.", ""]
    if c.cautions:
        lines += ["Read with care:", "", *[f"- {x}" for x in c.cautions], ""]
    if c.rules:
        lines += ["| Rule | About | First | Second |", "| --- | --- | --- | --- |"]
        lines += [f"| `{r.rule}` | {r.about or ''} | {_outcome(r.first_outcome)} | {_outcome(r.second_outcome)} |"
                  for r in c.rules]
    else:
        lines.append("No rule changed its outcome.")
    if c.measurements:
        lines += ["", "| Measure | First | Second | Second is | Why |", "| --- | --- | --- | --- | --- |"]
        lines += [f"| {m.metric} | {_num(m.first)} | {_num(m.second)} | {WORDS[m.change]} | {m.basis} |"
                  for m in c.measurements]
    return "\n".join(lines)


def explain_trend(t: MetricTrend) -> str:
    lines = [f"## {t.metric}", "", "| Entry | Recorded (UTC) | Subject | Value (95% interval) | Groups | Decision |",
             "| --- | --- | --- | --- | --- | --- |"]
    lines += [f"| {p.seq} | {p.recorded_at[:19].replace('T', ' ')} | {p.subject_id} | {_num(p.measurement)} | "
              f"{p.measurement.groups or ''} | {_outcome(p.outcome)} |" for p in t.points]
    lines += ["", f"Last against first: {WORDS[t.change]} ({t.basis})."]
    return "\n".join([*lines, *[f"Read with care: {x}" for x in t.cautions]])


def explain_alerts(found: AlertList) -> str:
    if not found.total:
        return "No alerts."
    lines = [f"{found.total} alert(s)", "", "| Entry | Recorded (UTC) | Subject | Alert | What | Decision |",
             "| --- | --- | --- | --- | --- | --- |"]
    lines += [f"| {a.seq} | {a.recorded_at[:19].replace('T', ' ')} | {a.subject_id} | "
              f"{a.alert.kind.replace('_', ' ')} | {a.alert.message} | {_outcome(a.outcome)} |" for a in found.alerts]
    if len(found.alerts) < found.total:
        lines += ["", f"Showing the newest {len(found.alerts)}. Use --limit for more."]
    return "\n".join(lines)


def explain_check(check: HistoryCheck) -> str:
    if check.ok:
        if not check.n_entries:
            return "The history is empty."
        if check.head is None:
            return f"{check.n_entries} entries check out. This is {check.problem}."
        return (f"The history is intact: {check.n_entries} entries, each following from the one before.\n"
                f"Head: {check.head}\n"
                "Keep a copy of the head somewhere else, and give it to --expect-head next time.")
    return f"THE HISTORY HAS BEEN CHANGED: {check.problem}.\n{check.n_entries} entries before that point check out."
