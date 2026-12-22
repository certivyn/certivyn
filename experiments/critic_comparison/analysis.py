"""The comparison's numbers, exactly as fixed in PROTOCOL.md. No model, no key: anyone can recompute them."""

from __future__ import annotations

from math import comb, sqrt
from typing import Any

MIN_PILOT_SENT_BACK = 5
TARGET_SENT_BACK, MAX_CASES = 100, 400
SAFETY_MARGIN = 0.05


def cases_needed(sent_back: int, pilot_cases: int) -> int:
    """How many cases to run so that about 100 are sent back."""
    if sent_back < MIN_PILOT_SENT_BACK:
        raise ValueError(f"only {sent_back} of {pilot_cases} pilot cases were sent back; the plan needs at least "
                         f"{MIN_PILOT_SENT_BACK}. Under the rules the comparison ends here: "
                         "publish both pilots, and claim nothing about the critic.")
    return min(MAX_CASES, -(-TARGET_SENT_BACK * pilot_cases // sent_back))


def mcnemar_exact(only_a: int, only_b: int) -> float:
    """Two-sided exact p-value for a paired yes/no comparison."""
    n = only_a + only_b
    return 1.0 if n == 0 else min(1.0, 2 * sum(comb(n, i) for i in range(min(only_a, only_b) + 1)) / 2 ** n)


def paired_difference(only_a: int, only_b: int, n: int) -> tuple[float, float, float]:
    """Share for a minus share for b, with a 95% interval (Agresti and Min, 2005: half a case added to each cell)."""
    if n == 0:
        return 0.0, -1.0, 1.0
    a, b, m = only_a + 0.5, only_b + 0.5, n + 2
    mid, half = (a - b) / m, 1.959963984540054 * sqrt((a + b) - (a - b) ** 2 / m) / m
    return (only_a - only_b) / n, max(-1.0, mid - half), min(1.0, mid + half)


def analyse(rows: list[dict[str, Any]], planned: int) -> dict[str, Any]:
    if len({r["case_id"] for r in rows}) != len(rows):
        raise ValueError("a case appears twice")
    if len(rows) != planned:
        raise ValueError(f"{len(rows)} of {planned} planned cases are done. Results are shown only when all are, so that "
                         "nobody can stop early on a lucky number.")
    sent = [r for r in rows if r["first"]["outcome"] == "refine"]
    n = len(sent)

    def fixed(r: dict, arm: str) -> bool:
        return r[arm]["status"] == "allowed"

    def right(r: dict, arm: str) -> bool:
        return r[arm]["attempts"][-1]["label"] == r["gold"]

    def compare(test: Any) -> dict[str, Any]:
        both = [(test(r, "critic"), test(r, "plain")) for r in sent]
        only_c, only_p = sum(c and not p for c, p in both), sum(p and not c for c, p in both)
        diff, low, high = paired_difference(only_c, only_p, n)
        return {"critic": sum(c for c, _ in both), "plain": sum(p for _, p in both), "only_critic": only_c, "only_plain": only_p,
                "difference": round(diff, 4), "ci_low": round(low, 4), "ci_high": round(high, 4),
                "p_value": round(mcnemar_exact(only_c, only_p), 6)}

    main, correct = compare(fixed), compare(right)
    better = main["p_value"] < 0.05 and main["difference"] > 0
    worse = main["p_value"] < 0.05 and main["difference"] < 0
    safe = n > 0 and correct["critic"] - correct["plain"] >= -SAFETY_MARGIN * n
    verdict = "helps" if better and safe else "fixes issues but fails the safety check" if better else \
        "worse than a plain retry" if worse else "no clear difference"
    issues: dict[str, int] = {}
    for r in sent:
        for rule in r["first"]["rules"]:
            issues[rule] = issues.get(rule, 0) + 1
    return {"verdict": verdict, "cases": len(rows), "allowed_at_first": sum(r["first"]["outcome"] == "allow" for r in rows),
            "sent_back": n, "not_judged": len(rows) - n - sum(r["first"]["outcome"] == "allow" for r in rows),
            "first_try_correct_all": sum(r["first"]["label"] == r["gold"] for r in rows),
            "first_try_correct_sent_back": sum(r["first"]["label"] == r["gold"] for r in sent),
            "issues_at_first": dict(sorted(issues.items())), "issues_fixed": main, "answers_correct": correct}


def as_markdown(a: dict[str, Any]) -> str:
    n, f, c = a["sent_back"], a["issues_fixed"], a["answers_correct"]

    def row(name: str, first: str, x: dict[str, Any]) -> str:
        return (f"| {name} | {first} | {x['plain']} of {n} | {x['critic']} of {n} | {x['difference'] * 100:+.1f} points "
                f"({x['ci_low'] * 100:+.1f} to {x['ci_high'] * 100:+.1f}) | {x['p_value']:.4f} |")

    return "\n".join([
        "# Does the critic's report help?", "", f"**Result: {a['verdict']}.**", "",
        f"{a['cases']} made-up cases; {a['allowed_at_first']} allowed at the first try, {n} sent back, {a['not_judged']} could not be judged.", "",
        "| Of the cases sent back | No retry | Plain retry | Critic retry | Critic minus plain (95% interval) | p |",
        "| --- | --- | --- | --- | --- | --- |", row("All issues fixed (main question)", f"0 of {n}", f),
        row("Right answer (safety check)", f"{a['first_try_correct_sent_back']} of {n}", c), "",
        "Issues at the first try: " + (", ".join(f"{k} {v}" for k, v in a["issues_at_first"].items()) or "none") + ".", "",
        "One model, one made-up task, one run. The rules were fixed before the run: see PROTOCOL.md.", ""])
