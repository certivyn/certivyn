"""Command line: certivyn validate-policy | gate-runs | gate-release | explain | review | policies."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Optional

from certivyn import __version__
from certivyn.gate import gate_benchmark, gate_release, gate_runs
from certivyn.policies import PolicyError, list_example_policies, load_policy, validate_policy
from certivyn.reporting import explain_decision
from certivyn.review import record_review
from certivyn.schemas.decision import GateDecision

EXIT = {"allow": 0, "refine": 3, "human_review": 4}


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    rows = []
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if line.strip():
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError as exc:
                raise SystemExit(f"{path}:{n}: not valid JSON: {exc}") from exc
    return rows


def _sources(pairs: Optional[list[str]]) -> Optional[dict[str, str]]:
    if not pairs:
        return None
    out = {}
    for pair in pairs:
        if "=" not in pair:
            raise SystemExit(f"--source needs id=path, got {pair!r}")
        sid, path = pair.split("=", 1)
        out[sid] = Path(path).read_text(encoding="utf-8")
    return out


def _policy(arg: str):
    try:
        path = Path(arg)
        if not path.exists():
            named = [p for p in list_example_policies() if p.stem == arg]
            if not named:
                raise SystemExit(f"no policy file {arg!r} and no example policy of that name "
                                 f"(examples: {', '.join(p.stem for p in list_example_policies())})")
            path = named[0]
        return load_policy(path)
    except PolicyError as exc:
        for p in exc.check.problems:
            print(f"policy problem: {p.field}: {p.message}", file=sys.stderr)
        raise SystemExit(2) from exc


def _dump(model: Any) -> str:
    return json.dumps(model.model_dump(mode="json"), sort_keys=True, ensure_ascii=False)


def _log(path: Optional[Path], kind: str, records: Iterable[Any]) -> None:
    """Append-only log: one line per record, with the time it was logged. The records themselves hold no
    clock time, so the same input always gives the same decision bytes."""
    if path is None:
        return
    now = datetime.now(timezone.utc).isoformat()
    with path.open("a", encoding="utf-8") as fh:
        for rec in records:
            fh.write(json.dumps({"logged_at": now, "type": kind, "record": rec.model_dump(mode="json")},
                                sort_keys=True, ensure_ascii=False) + "\n")


def _worst(decisions: list[GateDecision]) -> int:
    return max((EXIT[d.outcome] for d in decisions), default=0)


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(prog="certivyn", description="The Measurement Gate for clinical AI agents.")
    ap.add_argument("--version", action="version", version=f"certivyn {__version__}")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("policies", help="list the example policies")

    s = sub.add_parser("validate-policy", help="check a policy and list every problem")
    s.add_argument("policy")

    s = sub.add_parser("gate-runs", help="gate live agent runs (JSON lines, one run per line)")
    s.add_argument("runs", type=Path)
    s.add_argument("--policy", required=True, help="a policy file, or an example policy's name")
    s.add_argument("--source", action="append", metavar="ID=PATH", help="a source text, e.g. protocol=protocol.txt")
    s.add_argument("--attempt", type=int, default=1, help="attempt number for every run (default 1)")
    s.add_argument("--out", type=Path, help="write decisions here as JSON lines (default: print them)")
    s.add_argument("--log", type=Path, help="append decisions to this log, with the time")
    s.add_argument("--explain", action="store_true", help="print each decision in plain words")

    s = sub.add_parser("gate-release", help="gate an agent version from a Concordyn report")
    g = s.add_mutually_exclusive_group(required=True)
    g.add_argument("--report", type=Path, help="a Concordyn report (JSON)")
    g.add_argument("--pack", nargs=2, metavar=("PACK_ID", "RUN_ID"), help="score a Concordyn reference run")
    s.add_argument("--policy", required=True)
    s.add_argument("--subject", help="what is being judged, e.g. the agent's version")
    s.add_argument("--out", type=Path)
    s.add_argument("--log", type=Path)
    s.add_argument("--explain", action="store_true")

    s = sub.add_parser("explain", help="explain a saved decision in plain words")
    s.add_argument("decision", type=Path)

    s = sub.add_parser("review", help="record a person's decision on a gate decision")
    s.add_argument("decision", type=Path, help="the decision (JSON)")
    s.add_argument("--outcome", required=True, choices=["allow", "refine", "reject"])
    s.add_argument("--actor", required=True, help="who decided")
    s.add_argument("--reason", required=True, help="why (at least 10 characters)")
    s.add_argument("--log", type=Path, required=True, help="append the review to this log")

    a = ap.parse_args(argv)
    if a.cmd == "policies":
        for p in list_example_policies():
            pol = load_policy(p)
            gates = [n for n in ("run_gate", "release_gate") if getattr(pol, n) is not None]
            print(f"{pol.policy_id}  (version {pol.version}; {', '.join(gates)})  {p}")
        return 0
    if a.cmd == "validate-policy":
        check = validate_policy(Path(a.policy))
        print(json.dumps(check.as_dict(), indent=2))
        return 0 if check.ok else 2
    if a.cmd == "gate-runs":
        policy = _policy(a.policy)
        runs = _read_jsonl(a.runs)
        attempts = {str(r.get("record_id")): a.attempt for r in runs} if a.attempt != 1 else None
        decisions = gate_runs(runs, policy, sources=_sources(a.source), attempts=attempts)
        text = "\n".join(_dump(d) for d in decisions) + "\n"
        if a.out:
            a.out.write_text(text, encoding="utf-8")
        elif not a.explain:
            sys.stdout.write(text)
        if a.explain:
            for d in decisions:
                print(explain_decision(d))
        _log(a.log, "decision", decisions)
        counts = {k: sum(d.outcome == k for d in decisions) for k in EXIT}
        print(f"{len(decisions)} run(s): {counts['allow']} allow, {counts['refine']} refine, "
              f"{counts['human_review']} human review", file=sys.stderr)
        return _worst(decisions)
    if a.cmd == "gate-release":
        policy = _policy(a.policy)
        if a.pack:
            decision = gate_benchmark(a.pack[0], a.pack[1], policy, subject_id=a.subject)
        else:
            decision = gate_release(json.loads(a.report.read_text(encoding="utf-8")), policy, subject_id=a.subject)
        if a.out:
            a.out.write_text(_dump(decision) + "\n", encoding="utf-8")
        print(explain_decision(decision) if a.explain or not a.out else decision.outcome)
        _log(a.log, "decision", [decision])
        return EXIT[decision.outcome]
    if a.cmd == "explain":
        print(explain_decision(json.loads(a.decision.read_text(encoding="utf-8"))))
        return 0
    if a.cmd == "review":
        rec = record_review(json.loads(a.decision.read_text(encoding="utf-8")), a.outcome, a.actor, a.reason)
        _log(a.log, "review", [rec])
        print(_dump(rec))
        return 0
    return 1


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
