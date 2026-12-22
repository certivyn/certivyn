# Run history

New in 0.2 (in development). Optional: the gate works the same with or without it.

A run history is one local SQLite file. It needs no server and no extra install, makes no network
calls, and answers three questions: what was decided, did the agent get better or worse, and has
anyone changed the record?

```
certivyn gate-release --report v1.json --policy my-policy.yaml --subject v1 --store history.db --project t2d
certivyn gate-release --report v2.json --policy my-policy.yaml --subject v2 --store history.db --project t2d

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

Over MCP: set `CERTIVYN_STORE` to the file, then use `list_runs`, `compare_runs`, `get_metric_trend` and
`verify_history`. They only read. Saving over MCP waits for access control, later in 0.2.

## What is stored

| Entry | Holds |
| --- | --- |
| Release decision | The decision and, when its report is given, summary numbers: rates, subgroup gaps, calibration error and counts. Not the report, and no patient identifiers from it |
| Run decision | The decision on one live run: its `record_id` and reasons. **A reason can quote a value from the run**, such as "egfr: 82 at the decision, given 28" |
| Review | The person's name, outcome and reason, as they wrote it |

So a history of live runs on real patients is patient data. Keep it where such data may be kept, and use
record IDs that do not identify a person. `*.db` files are in this repository's `.gitignore`.

`--project` and `--tenant` label entries so one file can hold several agents or teams. Give each agent and
task its own project: a trend that mixes them means nothing. They are labels, not access control: anyone
who can read the file can read all of it.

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

## Better, worse, or not clearly different

`compare` and `trend` call a change better or worse only when the two 95% intervals do not overlap. This is a
cautious rule, not a statistical test: two versions scored on the same patients can truly differ and still
overlap. Counts (silent failures, runs decided after an error) are compared as counts. Calibration error has no
interval, so it is always "not clearly different" unless identical.

Both list reasons the results may not be comparable: a different policy, different Concordyn settings or
version, a different number of records, or a gap whose two groups changed.

## Logs from 0.1

```
certivyn import-log gate.log.jsonl --store history.db --project t2d
```

Every line is imported, or none if any line is bad, with each problem listed. Running it twice adds nothing
twice. Imported entries keep the time in the log and are marked `imported`: the chain can vouch for them only
from the day they were imported. Old logs hold no summary numbers, so imported decisions do not appear in trends.
