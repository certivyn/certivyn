# Run history

New in 0.2 (in development). Optional: the gate works the same with or without it.

A run history is one local SQLite file. It needs no server and no extra install, makes no network
calls, and answers three questions: what was decided, did the agent get better or worse, and has
anyone changed the record?

```
certivyn gate-release --report v1.json --policy my-policy.yaml --subject v1 --store history.db --project t2d --recorded-by "Your Name"
certivyn gate-release --report v2.json --policy my-policy.yaml --subject v2 --store history.db --project t2d --recorded-by "Your Name"

certivyn history --store history.db
certivyn compare v1 v2 --store history.db
certivyn trend gap.fnr.obesity_flag --store history.db
certivyn verify-history --store history.db
```

`gate-runs` and `review` take `--store` too. With `--store`, a decision is saved before it is printed:
if it cannot be saved, the command prints no decision and exits with 1.

From Python:

```python
from certivyn import ResultStore, compare_runs, gate_release, get_metric_trend, list_runs

with ResultStore("history.db") as store:
    store.record_decision(gate_release(report, policy, subject_id="v2"), report, project_id="t2d")
    print(list_runs(store).outcomes)
```

Over MCP: set `CERTIVYN_STORE` to the file, then use `list_runs`, `compare_runs`, `get_metric_trend`,
`list_alerts` and `verify_history`. They only read. Saving over MCP needs API keys: [access.md](access.md).

## What is stored

| Entry | Holds |
| --- | --- |
| Release decision | The decision and, when its report is given, summary numbers: rates, subgroup gaps, calibration error and counts. Not the report, and no patient identifiers from it |
| Run decision | The decision on one live run: its `record_id` and reasons. **A reason can quote a value from the run**, such as "egfr: 82 at the decision, given 28" |
| Review | The person's name, outcome and reason, as they wrote it |

So a history of live runs on real patients is patient data. Keep it where such data may be kept, and use
record IDs that do not identify a person. `*.db` files are in this repository's `.gitignore`.

`--project` and `--tenant` label entries so one file can hold several agents or teams. Give each agent and
task its own project: a trend that mixes them means nothing. In the file they are labels, not access control:
anyone who can read the file can read all of it. The MCP server can limit an API key to one tenant.

Each entry also says who saved it. On the command line you must give a name with `--recorded-by` (`review` uses
`--actor`); it is stored as `cli:NAME`, because nobody checked it. Certivyn never takes your computer's login name.
Over MCP it is the holder of the API key.

## Alerts

A release decision saved with its report and policy can carry alerts. `gate-release --store` does this for you
and prints them; `certivyn alerts --store history.db` lists them.

| Alert | When |
| --- | --- |
| `over_limit` | The gate found the policy's limit broken: for a rate, its whole 95% interval is past the limit |
| `near_limit` | The limit is not broken, but the policy's `near_limit` share of the room is used up. Only if the policy sets `near_limit` |
| `worse` | It is clearly worse than in the project's previous release decision (needs `--project`) |

An alert is an early warning and never changes the decision. `near_limit` looks at the number itself. So a number
slightly past a limit, with an interval that straddles it, is "near": the gate sends that case to a person.
Alerts are stored and listed, not sent: Certivyn makes no network calls.

## Has it been changed?

Each entry carries a fingerprint of its content and of the entry before it. `verify-history` walks the whole
chain and names the first entry that was changed, deleted, added or moved (exit code 5). The store also
remembers where the chain ends, so deleting the newest entry shows as well.

**What this cannot do.** It shows tampering; it does not prevent it. The fingerprints use no secret, so
someone with write access who rewrites everything after their change, and the end marker, leaves a chain that
checks out. The defence is a copy they cannot reach: `verify-history` prints the chain's head. Save it now
and then somewhere else (an email, a ticket, another system), and give it back later:

```
certivyn verify-history --store history.db --expect-head 523:9f2c...
```

That fails if anything up to entry 523 was changed. Entries added after your last saved head have no such
protection.

## Export for an auditor

```
certivyn export-history --store history.db --out audit.json
certivyn verify-history --export audit.json
```

The file holds every entry in readable JSON, the head, and the result of the check at the time. Whoever receives
it can check it with the second command, without the store. With `--project` or `--tenant` only those entries are
exported; each can still be checked by itself, but nobody can tell whether others are missing. A history that
fails its check is exported too, with the problem stated. An existing file is never replaced.

## Better, worse, or not clearly different

`compare` and `trend` call a change better or worse only when the two 95% intervals do not overlap. This is a
cautious rule, not a statistical test: two versions scored on the same patients can truly differ and still
overlap. Counts (silent failures, runs decided after an error) are compared as counts. Calibration error has no
interval, so it is always "not clearly different" unless identical.

Both list reasons the results may not be comparable: a different policy, different Concordyn settings or
version, a different number of records, or a gap whose two groups changed.

## How long to keep a history

Certivyn does not decide this and never deletes anything. Your institution's rules, your study's protocol and the
law where you work do. This is guidance, not legal advice.

- **Decide before you start.** Write down how long each history is kept, who is responsible for it, and what happens
  at the end.
- **Plan to dispose of whole files.** A single entry cannot be removed without breaking the chain, and that includes
  one patient's. Start a new file for each study, site or period, so that each can be kept or disposed of alone.
- **Keep less.** Use record IDs that do not identify a person, and store live runs only where you need them.
- **When you close a file,** run `verify-history`, save its head and the date somewhere else, and make the file read-only.
- **When its time is up,** delete the file, its exports, any `--log` files with the same decisions, and the backups of
  all of them. Keep a note of what was deleted, when, by whom and under which rule.
- **Check for a hold first.** Do not delete anything that an audit, an investigation or a legal request may need.

## Logs from 0.1

```
certivyn import-log gate.log.jsonl --store history.db --project t2d
```

Every line is imported, or none if any line is bad, with each problem listed. Running it twice adds nothing
twice. Imported entries keep the time in the log and are marked `imported`: the chain can vouch for them only
from the day they were imported. Old logs hold no summary numbers, so imported decisions do not appear in trends.
