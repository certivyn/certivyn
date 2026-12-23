"""Command line. Deciding: policies, validate-policy, gate-runs, gate-release, explain, critique, review.
Run history (--store): history, compare, trend, alerts, verify-history, import-log, export-history.
Access to the MCP server: keys. What agents may remember: memory."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Optional, get_args

from certivyn import __version__
from certivyn.access import AccessError, KeyFile, Permission
from certivyn.gate import gate_release, gate_runs
from certivyn.memory import MemoryStore, MemoryStoreError
from certivyn.orchestration.critic import critique_run
from certivyn.policies import PolicyError, list_example_policies, load_policy, validate_policy
from certivyn.reporting import explain_decision
from certivyn.reporting.explain import explain_report
from certivyn.reporting.history import explain_alerts, explain_check, explain_comparison, explain_runs, explain_trend
from certivyn.review import record_review
from certivyn.schemas.decision import GateDecision
from certivyn.storage import (
    ResultStore,
    StoreError,
    compare_runs,
    export_history,
    get_metric_trend,
    list_alerts,
    list_runs,
    verify_export,
)

EXIT = {"allow": 0, "refine": 3, "human_review": 4}
EXIT_HISTORY_CHANGED = 5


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


def _store_options(s: argparse.ArgumentParser) -> None:
    s.add_argument("--store", type=Path, help="save to this run history (a file; created if missing)")
    s.add_argument("--project", help="with --store: file it under this project")
    s.add_argument("--tenant", help="with --store: file it under this tenant (a team or site)")
    s.add_argument("--recorded-by", metavar="NAME", help="with --store: the person or system saving this")


def _saver(ap: argparse.ArgumentParser, a: argparse.Namespace) -> Optional[str]:
    """Who is saving, as they said. Never guessed from the computer's login name, which is personal information.
    Marked cli: because the command line does not check it; the MCP server's keys do."""
    if not a.store:
        return None
    name = (a.recorded_by or getattr(a, "actor", None) or "").strip()
    if not name:
        ap.error("--store needs --recorded-by NAME: the person or system saving this")
    return f"cli:{name}"


def _history_command(sub: Any, name: str, help: str) -> argparse.ArgumentParser:
    s = sub.add_parser(name, help=help)
    s.add_argument("--store", type=Path, required=True, help="the run history")
    s.add_argument("--project")
    s.add_argument("--tenant")
    s.add_argument("--json", action="store_true", help="print JSON instead of a table")
    return s


def _keys(ap: argparse.ArgumentParser, a: argparse.Namespace) -> int:
    keys = KeyFile(a.file)
    if a.action == "add":
        if not a.actor:
            ap.error("keys add needs --actor")
        token, record = keys.add(a.actor, a.allow, tenant_id=a.tenant)
        print(f"Key {record.key_id} for {record.actor} ({', '.join(sorted(record.permissions))}). "
              "Copy it now: it is not saved and cannot be shown again.", file=sys.stderr)
        print(token)
    elif a.action == "revoke":
        if not a.id:
            ap.error("keys revoke needs --id")
        print(f"Key {keys.revoke(a.id).key_id} no longer works.")
    else:
        for k in keys.records():
            state = f"revoked {k.revoked_at}" if k.revoked_at else "active"
            where = f"; tenant {k.tenant_id}" if k.tenant_id else ""
            print(f"{k.key_id}  {k.actor}  ({', '.join(sorted(k.permissions))}{where})  {state}")
    return 0


def _memory_parser(sub: Any) -> None:
    m = sub.add_parser("memory", help="facts an agent may keep between runs, each with its source and an end date")
    actions = m.add_subparsers(dest="action", required=True)

    def action(name: str, help: str, *, policy: bool = False, who: bool = True, why: bool = False) -> argparse.ArgumentParser:
        s = actions.add_parser(name, help=help)
        s.add_argument("--store", type=Path, required=True, help="the memory (a file)")
        s.add_argument("--tenant", help="only this tenant's facts (a team or site)")
        if policy:
            s.add_argument("--memory-policy", type=Path, required=True, help="how long facts are kept (a YAML file)")
        if who:
            s.add_argument("--actor", required=True, metavar="NAME", help="the person or system doing this")
        if why:
            s.add_argument("--reason", required=True, help="why (at least 10 characters). Kept for good: leave the fact out of it")
        return s

    s = action("save", "remember one fact from a run that the gate allows or a person approved", policy=True)
    s.add_argument("--fact", type=Path, required=True, help="the fact (JSON): subject_id, key, value, quotes")
    s.add_argument("--run", type=Path, required=True, help="the run it came from (JSON)")
    s.add_argument("--policy", required=True, help="the gate policy for that run")
    s.add_argument("--source", action="append", required=True, metavar="ID=PATH", help="a source text, e.g. labs=labs.txt")
    s.add_argument("--attempt", type=int, default=1)
    s.add_argument("--review", type=Path, help="a person's approval of the gate's decision (JSON, from certivyn review)")
    s = action("read", "one subject's current facts", policy=True, why=True)
    s.add_argument("--subject", required=True)
    s.add_argument("--key", action="append", help="only this key (repeat for more)")
    s.add_argument("--limit", type=int)
    s = action("provenance", "one fact and every fact it was built from", why=True)
    s.add_argument("--fact-id", required=True)
    s = action("forget", "remove a fact and everything built from it, or all of one subject's facts", why=True)
    g = s.add_mutually_exclusive_group(required=True)
    g.add_argument("--fact-id")
    g.add_argument("--subject")
    action("purge", "remove the text of facts past their end date")
    s = action("log", "who used the memory, newest first", who=False)
    s.add_argument("--subject")
    s.add_argument("--fact-id")
    s = action("verify", "check that no fact and no log entry was changed", who=False)
    s.add_argument("--expect-head", metavar="SEQ:HASH")


def _memory(a: argparse.Namespace) -> int:
    def read(path: Path) -> Any:
        return json.loads(path.read_text(encoding="utf-8"))

    who = f"cli:{a.actor.strip()}" if getattr(a, "actor", "").strip() else ""  # said, not checked: as in the run history
    with MemoryStore(a.store, getattr(a, "memory_policy", None), tenant_id=a.tenant,
                     must_exist=a.action != "save") as memory:
        if a.action == "save":
            print(_dump(memory.save(read(a.fact), run=read(a.run), gate_policy=_policy(a.policy), sources=_sources(a.source) or {},
                                    recorded_by=who, attempt=a.attempt, review=read(a.review) if a.review else None)))
        elif a.action == "read":
            print(_dump(memory.retrieve(a.subject, reason=a.reason, actor=who, keys=a.key, limit=a.limit)))
        elif a.action == "provenance":
            print(_dump(memory.provenance(a.fact_id, reason=a.reason, actor=who)))
        elif a.action == "forget":
            print(_dump(memory.forget(a.fact_id, subject_id=a.subject, reason=a.reason, actor=who)))
        elif a.action == "purge":
            print(f"{len(memory.purge(actor=who))} expired fact(s) removed.")
        elif a.action == "log":
            for entry in memory.log(subject_id=a.subject, fact_id=a.fact_id):
                print(_dump(entry))
        else:
            check = memory.verify(a.expect_head)
            if not check.ok:
                print(f"PROBLEM: {check.problem}")
                return EXIT_HISTORY_CHANGED
            print(f"The memory is intact: {check.n_facts} fact(s), {check.n_entries} log entries."
                  + (f"\nHead: {check.head}\nKeep a copy of the head somewhere else, and give it to --expect-head next time." if check.head else ""))
    return 0


def main(argv: Optional[list[str]] = None) -> int:
    try:
        return _main(argv)
    except (AccessError, MemoryStoreError, StoreError, ValueError) as exc:
        # Any failure is a non-zero exit, so a script never mistakes "could not record" for "allow".
        print(f"certivyn: {exc}", file=sys.stderr)
        return 1


def _main(argv: Optional[list[str]] = None) -> int:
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
    _store_options(s)
    s.add_argument("--explain", action="store_true", help="print each decision in plain words")

    s = sub.add_parser("critique", help="say what to fix in live agent runs (JSON lines); decides and stores nothing")
    s.add_argument("runs", type=Path)
    s.add_argument("--policy", required=True, help="a policy file, or an example policy's name")
    s.add_argument("--source", action="append", metavar="ID=PATH", help="a source text, e.g. protocol=protocol.txt")
    s.add_argument("--attempt", type=int, default=1, help="attempt number for every run (default 1)")
    s.add_argument("--explain", action="store_true", help="plain words, only for runs with something to fix")

    s = sub.add_parser("gate-release", help="gate an agent version from a Concordyn report")
    g = s.add_mutually_exclusive_group(required=True)
    g.add_argument("--report", type=Path, help="a Concordyn report (JSON)")
    g.add_argument("--pack", nargs=2, metavar=("PACK_ID", "RUN_ID"), help="score a Concordyn reference run")
    s.add_argument("--policy", required=True)
    s.add_argument("--subject", help="what is being judged, e.g. the agent's version")
    s.add_argument("--out", type=Path)
    s.add_argument("--log", type=Path)
    _store_options(s)
    s.add_argument("--explain", action="store_true")

    s = sub.add_parser("explain", help="explain a saved decision in plain words")
    s.add_argument("decision", type=Path)

    s = sub.add_parser("review", help="record a person's decision on a gate decision")
    s.add_argument("decision", type=Path, help="the decision (JSON)")
    s.add_argument("--outcome", required=True, choices=["allow", "refine", "reject"])
    s.add_argument("--actor", required=True, help="who decided")
    s.add_argument("--reason", required=True, help="why (at least 10 characters)")
    s.add_argument("--log", type=Path, help="append the review to this log")
    _store_options(s)

    s = _history_command(sub, "history", "list stored decisions, newest first")
    s.add_argument("--kind", choices=["run", "release"])
    s.add_argument("--outcome", choices=list(EXIT))
    s.add_argument("--subject", help="only decisions about this run or agent version")
    s.add_argument("--policy", help="only decisions by this policy_id")
    s.add_argument("--since", help="from this date or time, e.g. 2027-01-31")
    s.add_argument("--until", help="before this date or time")
    s.add_argument("--limit", type=int, default=50)

    s = _history_command(sub, "compare", "what changed between two stored decisions")
    s.add_argument("first", help="an entry number, or a subject (its latest decision)")
    s.add_argument("second")

    s = _history_command(sub, "trend", "one measure across stored release decisions")
    s.add_argument("metric", help="e.g. fnr, accuracy or gap.fnr.obesity_flag")
    s.add_argument("--subject")
    s.add_argument("--policy")

    s = _history_command(sub, "alerts", "list stored alerts, newest first")
    s.add_argument("--kind", choices=["over_limit", "near_limit", "worse"])
    s.add_argument("--metric")
    s.add_argument("--since")
    s.add_argument("--until")
    s.add_argument("--limit", type=int, default=50)

    s = sub.add_parser("verify-history", help="check that no stored record was changed or deleted")
    g = s.add_mutually_exclusive_group(required=True)
    g.add_argument("--store", type=Path)
    g.add_argument("--export", type=Path, help="check a file made by export-history instead")
    s.add_argument("--expect-head", metavar="SEQ:HASH", help="a head you copied earlier: must still be in the chain")
    s.add_argument("--json", action="store_true")

    s = sub.add_parser("import-log", help="add a --log file to a run history")
    s.add_argument("log_file", type=Path)
    s.add_argument("--store", type=Path, required=True)
    s.add_argument("--project")
    s.add_argument("--tenant")

    s = sub.add_parser("export-history", help="write the history to a JSON file an auditor can check")
    s.add_argument("--store", type=Path, required=True)
    s.add_argument("--out", type=Path, required=True, help="a new file; an existing one is never replaced")
    s.add_argument("--project")
    s.add_argument("--tenant")

    s = sub.add_parser("keys", help="API keys for the MCP server")
    s.add_argument("action", choices=["add", "list", "revoke"])
    s.add_argument("--file", type=Path, required=True, help="the key file (holds fingerprints, never keys)")
    s.add_argument("--actor", help="add: the person or system the key is for")
    s.add_argument("--allow", nargs="+", choices=list(get_args(Permission)), default=["read"],
                   help="add: what it may do (default read). A key that saves can neither review nor forget")
    s.add_argument("--tenant", help="add: limit the key to this tenant")
    s.add_argument("--id", help="revoke: the key's id")

    _memory_parser(sub)

    a = ap.parse_args(argv)
    if a.cmd == "memory":
        return _memory(a)
    if a.cmd == "review" and not (a.log or a.store):
        ap.error("review needs --log or --store, or the review would be lost")
    saver = _saver(ap, a) if a.cmd in ("gate-runs", "gate-release", "review") else None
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
        # Record first: a decision that could not be recorded is never printed as if it had been.
        if a.store:
            with ResultStore(a.store) as store:
                store.record_decisions(decisions, project_id=a.project, tenant_id=a.tenant,
                                       recorded_by=saver)
        _log(a.log, "decision", decisions)
        text = "\n".join(_dump(d) for d in decisions) + "\n"
        if a.out:
            a.out.write_text(text, encoding="utf-8")
        elif not a.explain:
            sys.stdout.write(text)
        if a.explain:
            for d in decisions:
                print(explain_decision(d))
        counts = {k: sum(d.outcome == k for d in decisions) for k in EXIT}
        print(f"{len(decisions)} run(s): {counts['allow']} allow, {counts['refine']} refine, "
              f"{counts['human_review']} human review", file=sys.stderr)
        return _worst(decisions)
    if a.cmd == "critique":
        policy, sources = _policy(a.policy), _sources(a.source)
        reports = [critique_run(r, policy, sources=sources, attempt=a.attempt) for r in _read_jsonl(a.runs)]
        for r in reports:
            if not a.explain:
                print(_dump(r))
            elif r.findings:
                print(explain_report(r))
        print(f"{sum(bool(r.findings) for r in reports)} of {len(reports)} run(s) have something to fix", file=sys.stderr)
        return 0
    if a.cmd == "gate-release":
        policy = _policy(a.policy)
        if a.pack:
            from concordyn.packs import FilesystemLoader

            report: Any = FilesystemLoader().load(a.pack[0]).evaluate(a.pack[1])
            decision = gate_release(report, policy, subject_id=a.subject or f"{a.pack[0]}/{a.pack[1]}")
        else:
            report = json.loads(a.report.read_text(encoding="utf-8"))
            decision = gate_release(report, policy, subject_id=a.subject)
        if a.store:
            with ResultStore(a.store) as store:
                entry = store.record_decision(decision, report, policy=policy, project_id=a.project,
                                              tenant_id=a.tenant, recorded_by=saver)
            for alert in entry.alerts:
                print(f"alert ({alert.kind.replace('_', ' ')}): {alert.message}", file=sys.stderr)
        _log(a.log, "decision", [decision])
        if a.out:
            a.out.write_text(_dump(decision) + "\n", encoding="utf-8")
        print(explain_decision(decision) if a.explain or not a.out else decision.outcome)
        return EXIT[decision.outcome]
    if a.cmd == "explain":
        print(explain_decision(json.loads(a.decision.read_text(encoding="utf-8"))))
        return 0
    if a.cmd == "review":
        rec = record_review(json.loads(a.decision.read_text(encoding="utf-8")), a.outcome, a.actor, a.reason)
        if a.store:
            with ResultStore(a.store) as store:
                store.record_review(rec, project_id=a.project, tenant_id=a.tenant, recorded_by=saver)
        _log(a.log, "review", [rec])
        print(_dump(rec))
        return 0
    if a.cmd == "import-log":
        with ResultStore(a.store) as store:
            added, skipped = store.import_log(a.log_file, project_id=a.project, tenant_id=a.tenant)
        print(f"{added} entries added, {skipped} already there")
        return 0
    if a.cmd == "keys":
        return _keys(ap, a)
    if a.cmd == "verify-history" and a.export:
        found = verify_export(a.export, a.expect_head)
        print(_dump(found) if a.json else explain_check(found))
        return 0 if found.ok else EXIT_HISTORY_CHANGED
    with ResultStore(a.store, read_only=True) as store:
        if a.cmd == "export-history":
            found = export_history(store, a.out, project_id=a.project, tenant_id=a.tenant)
            print(f"written to {a.out}\n{explain_check(found)}")
            return 0 if found.ok else EXIT_HISTORY_CHANGED
        if a.cmd == "verify-history":
            result: Any = store.verify(a.expect_head)
            text = explain_check(result)
        else:
            within = {"project_id": a.project, "tenant_id": a.tenant}
            if a.cmd == "history":
                result = list_runs(store, kind=a.kind, outcome=a.outcome, subject_id=a.subject, policy_id=a.policy,
                                   since=a.since, until=a.until, limit=a.limit, **within)
                text = explain_runs(result)
            elif a.cmd == "alerts":
                result = list_alerts(store, kind=a.kind, metric=a.metric, since=a.since, until=a.until,
                                     limit=a.limit, **within)
                text = explain_alerts(result)
            elif a.cmd == "compare":
                result = compare_runs(store, a.first, a.second, **within)
                text = explain_comparison(result)
            else:
                result = get_metric_trend(store, a.metric, subject_id=a.subject, policy_id=a.policy, **within)
                text = explain_trend(result)
        print(_dump(result) if a.json else text)
        if a.cmd == "verify-history" and not result.ok:
            return EXIT_HISTORY_CHANGED
        return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
