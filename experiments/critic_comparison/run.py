"""Run the critic comparison (second version). Steps: pilot, plan, full, report. Only pilot and full call the API and cost money.

    python experiments/critic_comparison/run.py pilot --env-file ../protoscreen/.env
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Callable, Optional

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from agent import EFFORT, MODEL, Model, StopRun, make_agent  # noqa: E402
from analysis import analyse, as_markdown, cases_needed  # noqa: E402
from cases import Case, make_cases  # noqa: E402

from certivyn import gate_run, load_policy  # noqa: E402
from certivyn.orchestration import RuleCritic, Supervisor  # noqa: E402
from certivyn.orchestration.supervisor import AgentRequest  # noqa: E402

SEED = 20261222
PILOT_CASES = 20
LIMITS = {"pilot": 0.50, "full": 10.00}  # US dollars, approved on 21 December 2026, and kept for the second version
FROZEN = ("PROTOCOL.md", "agent.py", "analysis.py", "cases.py", "policy.yaml", "run.py")
POLICY = load_policy(HERE / "policy.yaml")


def frozen_files() -> dict[str, str]:
    """Fingerprints of the files that define the comparison, the same on every operating system."""
    return {n: hashlib.sha256((HERE / n).read_bytes().replace(b"\r\n", b"\n")).hexdigest() for n in FROZEN}


def _brief(run: dict[str, Any], decision: Any) -> dict[str, Any]:
    steps = run.get("trajectory") or []
    return {"label": next((s["label"] for s in reversed(steps) if s.get("label")), None), "outcome": decision.outcome,
            "rules": [r.rule for r in decision.reasons if r.outcome != "allow"]}


def run_case(case: Case, model: Callable) -> dict[str, Any]:
    """One case: a shared first try and, if it is sent back, both kinds of retry from that same try."""
    task = case.task
    first = make_agent(case, model)(AgentRequest(record_id=case.case_id, task=task, attempt=1))
    checks = {"expected_facts": task, "sources": case.sources}
    decision = gate_run({"record_id": case.case_id, "expected_facts": task, **first}, POLICY, sources=case.sources)
    row: dict[str, Any] = {"case_id": case.case_id, "gold": case.label, "first": {**_brief(first, decision), "trajectory": first["trajectory"]}}
    if decision.outcome != "refine":
        return row
    arms = {"plain": None, "critic": RuleCritic()}
    for name in (("plain", "critic") if int(case.case_id[2:]) % 2 else ("critic", "plain")):
        done = Supervisor(make_agent(case, model, ready_first=first), POLICY, critic=arms[name]).start(case.case_id, task, **checks)
        attempts = []
        for a in done.attempts:
            entry = {"attempt": a.attempt, **_brief(a.run, a.decision)}
            if a.attempt > 1:
                entry["trajectory"] = a.run.get("trajectory") or []
            if a.report is not None:
                entry["report"] = a.report.model_dump(mode="json")["findings"]
            attempts.append(entry)
        row[name] = {"status": done.status, "attempts": attempts}
    return row


def recheck(rows: list[dict[str, Any]], kind: str) -> None:
    """Gate every saved try again, and work out every right answer again, so a changed results file is found."""
    cases = {c.case_id: c for c in make_cases(kind, max((int(r["case_id"][2:]) for r in rows), default=0), SEED)}
    for r in rows:
        case = cases.get(r["case_id"])
        if case is None or r["gold"] != case.label:
            raise ValueError(f"{r['case_id']}: not a case of this comparison, or its right answer was changed")
        for arm in ("first", "plain", "critic"):
            for n, a in enumerate([r["first"]] if arm == "first" else r.get(arm, {}).get("attempts", []), 1):
                run = {"trajectory": a["trajectory"] if "trajectory" in a else r["first"]["trajectory"]}
                d = gate_run({"record_id": case.case_id, "expected_facts": case.task, **run}, POLICY, sources=case.sources, attempt=n)
                if _brief(run, d) != {k: a[k] for k in ("label", "outcome", "rules")}:
                    raise ValueError(f"{r['case_id']}: the saved {arm} result does not match its own steps")
        if (r["first"]["outcome"] == "refine") != ("critic" in r and "plain" in r):
            raise ValueError(f"{r['case_id']}: a retry group is missing or should not be there")
        for arm in ("plain", "critic"):
            if arm in r and (r[arm]["status"] == "allowed") != (r[arm]["attempts"][-1]["outcome"] == "allow"):
                raise ValueError(f"{r['case_id']}: the saved {arm} status is wrong")


def read_rows(path: Path) -> list[dict[str, Any]]:
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()] if path.exists() else []


def run_all(kind: str, cases: list[Case], model: Any, out: Path, workers: int) -> None:
    """Run what is not done yet. Each finished case is saved at once, so stopping loses only the ones in progress."""
    done = {r["case_id"] for r in read_rows(out)}
    todo = [c for c in cases if c.case_id not in done]
    print(f"{kind}: {len(done)} of {len(cases)} cases already done; ${model.spent:.4f} spent of ${model.limit:.2f}")
    count, stop = len(done), None
    with ThreadPoolExecutor(max_workers=workers) as pool, out.open("a", encoding="utf-8", newline="\n") as fh:
        jobs = [pool.submit(run_case, c, model) for c in todo]
        for job in as_completed(jobs):
            if job.cancelled():
                continue
            problem = job.exception()
            if problem is not None:
                if stop is None:
                    stop = problem
                    for j in jobs:
                        j.cancel()
                continue
            fh.write(json.dumps(job.result(), ensure_ascii=False, sort_keys=True) + "\n")
            fh.flush()
            count += 1
            # Progress only: no results, so nobody is tempted to stop early.
            print(f"  {count}/{len(cases)} cases, ${model.spent:.4f} spent")
    if stop is not None:
        raise stop


def _key(env_file: Optional[Path]) -> str:
    """The API key, from a .env file or the environment. Never printed or saved."""
    if env_file is not None:
        if not env_file.exists():
            raise StopRun(f"no file {env_file}")
        for line in env_file.read_text(encoding="utf-8-sig").splitlines():
            name, _, value = line.strip().removeprefix("export ").partition("=")
            if name.strip() == "ANTHROPIC_API_KEY" and value.strip().strip("\"'"):
                return value.strip().strip("\"'")
        raise StopRun(f"{env_file} has no ANTHROPIC_API_KEY")
    if not os.environ.get("ANTHROPIC_API_KEY"):
        raise StopRun("no key: give --env-file, for example --env-file ../protoscreen/.env")
    return os.environ["ANTHROPIC_API_KEY"]


def _client(env_file: Optional[Path]) -> Any:
    try:
        from anthropic import Anthropic
    except ImportError:
        raise StopRun("this step needs the Anthropic package: pip install -r experiments/critic_comparison/requirements.txt") from None
    return Anthropic(api_key=_key(env_file), max_retries=4, timeout=300)


def _checked_plan(results: Path) -> dict[str, Any]:
    if not (results / "plan.json").exists():
        raise StopRun("no plan yet: run the pilot, then plan")
    plan = json.loads((results / "plan.json").read_text(encoding="utf-8"))
    changed = [n for n, h in frozen_files().items() if plan["files"].get(n) != h]
    if changed:
        raise StopRun(f"changed since the plan was fixed: {', '.join(changed)}. Restore them, or start again with a new plan.")
    return plan


def main(argv: Optional[list[str]] = None, *, client: Any = None, results: Path = HERE / "results_2") -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("step", choices=["pilot", "plan", "full", "report"])
    ap.add_argument("--env-file", type=Path, help="a .env file with ANTHROPIC_API_KEY")
    ap.add_argument("--workers", type=int, default=4, help="cases to run at the same time (default 4)")
    a = ap.parse_args(argv)
    results.mkdir(exist_ok=True)
    pilot_file, full_file, plan_file = results / "pilot.jsonl", results / "full.jsonl", results / "plan.json"
    try:
        if a.step in ("pilot", "full"):
            if a.step == "pilot":
                if plan_file.exists():
                    raise StopRun("the plan is already fixed, so the pilot is closed")
                n, out = PILOT_CASES, pilot_file
            else:
                n, out = _checked_plan(results)["cases"], full_file
            model = Model(client or _client(a.env_file), LIMITS[a.step], results / f"{a.step}_cost.jsonl")
            run_all(a.step, make_cases(a.step, n, SEED), model, out, a.workers)
            print(f"{a.step} finished: ${model.spent:.4f} spent.")
            if a.step == "full":
                return 0
        pilot = read_rows(pilot_file)
        if a.step in ("pilot", "plan"):
            if len(pilot) != PILOT_CASES:
                raise StopRun(f"{len(pilot)} of {PILOT_CASES} pilot cases are done: run pilot again")
            recheck(pilot, "pilot")
            sent = sum(r["first"]["outcome"] == "refine" for r in pilot)
            print(f"{sent} of {PILOT_CASES} pilot cases were sent back.")
            n = cases_needed(sent, PILOT_CASES)
            usd = Model(None, 0, results / "pilot_cost.jsonl").spent
            print(f"The full run needs {n} cases, about ${usd / PILOT_CASES * n:.2f} (limit ${LIMITS['full']:.2f}).")
            if a.step == "plan":
                if plan_file.exists():
                    raise StopRun("the plan is already fixed")
                plan = {"cases": n, "pilot_sent_back": sent, "pilot_cases": PILOT_CASES, "seed": SEED, "model": MODEL, "effort": EFFORT,
                        "limit_usd": LIMITS["full"], "files": frozen_files()}
                plan_file.write_text(json.dumps(plan, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
                print("Plan fixed in results_2/plan.json. Commit and push it before the full run.")
            return 0
        plan, rows = _checked_plan(results), read_rows(full_file)
        found = analyse(rows, plan["cases"])
        recheck(rows, "full")
        (results / "report.json").write_text(json.dumps(found, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
        (results / "report.md").write_text(as_markdown(found), encoding="utf-8", newline="\n")
        print(as_markdown(found))
        return 0
    except (StopRun, ValueError) as exc:
        print(f"Stopped: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
