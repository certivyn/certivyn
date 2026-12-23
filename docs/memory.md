# Memory

New in 0.4. An agent can remember facts between runs, each with the exact words it came from, an end date, and a
log of who used it.

**To try it now:** copy [examples/memory.py](https://github.com/certivyn/certivyn/blob/main/examples/memory.py) and run it. It needs no API key and no network.

## Saving a fact

```python
from certivyn.memory import MemoryStore

policy = {"policy_id": "screening-memory", "version": 1, "retention_days": 90, "max_facts_per_read": 20}
with MemoryStore("memory.db", policy) as memory:
    fact = memory.save(
        {"subject_id": "SYN-1", "key": "egfr", "value": 61, "quotes": [{"source_id": "labs", "text": "eGFR 61 mL/min"}]},
        run=run, gate_policy="my-policy.yaml", sources={"labs": labs_text}, recorded_by="screening-agent")
```

A fact is refused, with the reason, unless all of these hold:

| Rule | Why |
| --- | --- |
| Every quote is word for word in a source you give | No quote, no memory |
| The gate allows the run, or `review` is a person's approval of that decision | A wrong run must not teach the agent |
| The subject is the run's `record_id` or one of its expected facts | A fact must not land on the wrong patient |
| No other current fact about that subject has the same key, unless `replaces` names it | Two answers to one question are never both current |

The memory gates the run again itself, so nobody has to be believed about it. After a [Supervisor](orchestration.md) run, use its
last try:

```python
last = supervised.attempts[-1]
memory.save(fact, run=last.run, attempt=last.attempt, review=last.review, gate_policy=policy, sources=sources, recorded_by="agent")
```

## Reading

```python
found = memory.retrieve("SYN-1", keys=["egfr"], reason="Screening visit 2", actor="screening-agent")
```

A read names one subject and a reason, and returns that subject's current facts, newest first, up to `max_facts_per_read`. There is
no way to ask for everyone's. Three numbers say what was held back:

- `left_out`: current facts beyond the limit;
- `outdated`: facts that were replaced, or that were built from one that was;
- `expired`: facts past their end date.

## How long facts are kept

`retention_days` has no default: you decide. `keep_days` on a fact can shorten it, never extend it. A fact built from others
(`derived_from`) ends no later than they do.

An expired fact is never returned, but its text stays in the file until you run `purge`. Certivyn does not do that by itself, because
an audit or a legal request may need the text. Check first, then purge regularly.

## Forgetting

```python
memory.forget(fact_id, reason="Entered for the wrong visit", actor="Ann Reviewer")
memory.forget(subject_id="SYN-1", reason="Consent withdrawn", actor="Ann Reviewer")
```

- **It spreads.** Everything built from the fact is removed too, because it could still reveal it.
- **It overwrites.** The text is replaced with zeros in the file, not only unlisted.
- **It says what is left.** `older_versions_left` lists earlier facts that the removed ones had replaced. Forget them as well if
  they should go.

## The log

Every save, read, provenance check, forget and purge is logged in the same step as the act itself. What cannot be logged does not
happen. An entry holds the time, the person, the reason, the subject and the fact IDs. It **never holds a key, a value or a quote**, so
a forgotten fact does not live on there.

`memory.verify()` checks that no log entry and no fact was changed. As with the [run history](history.md), keep a copy of the head
somewhere else: someone who can rewrite the whole file can also rewrite its chain.

## Teams and sites

`MemoryStore("memory.db", policy, tenant_id="site-a")` holds only that site's facts, so the same patient code at two sites is never
mixed. Without a `tenant_id` you see only facts saved without one. `verify` checks the whole file.

## For agents, over MCP

Five tools: `store_fact`, `retrieve_facts`, `get_provenance`, `forget` and `audit_retrievals` ([mcp_tools.md](mcp_tools.md)). They exist only
when the server has API keys ([access.md](access.md)). An agent is not believed about anything that matters:

- **The server gates the run itself,** under the one policy its owner chose. The agent cannot pick an easier one.
- **A person's approval must be in the run history.** The agent saves the run with `save_run` (same policy and attempt), a person
  approves it with `save_review`, and then `store_fact` works. The person's last word counts.
- **The name in the log comes from the key.** So does the site, if the key is limited to one.
- **A key that saves cannot forget,** so an agent cannot erase its own tracks.

`purge` is on the command line and in Python only: someone should first check that nothing must be kept.

## Why these rules

Memory access has separate permissions to read, save and forget. A key that saves facts can neither forget them nor record reviews.
The server's owner, not the agent, chooses the gate policy for saving. A person's approval counts only if it is in the run history.
Facts can belong to one site, so the same patient code at two sites is never mixed.

## Command line

```
certivyn memory save --store memory.db --memory-policy memory.yaml --fact fact.json --run run.json --policy gate.yaml --source labs=labs.txt --actor NAME
certivyn memory read --store memory.db --memory-policy memory.yaml --subject SYN-1 --reason "Screening visit 2" --actor NAME
certivyn memory forget --store memory.db --fact-id fact_... --reason "Entered for the wrong visit" --actor NAME
certivyn memory provenance | purge | log | verify
```

Add `--tenant` for one site's facts. `verify` exits with code 5 if something was changed.

## Limits

- **The quote is checked, the meaning is not.** The memory proves that the words are in the source. It does not prove that the value says
  what the words say.
- **The log is kept for good,** with its subject IDs and reasons. Use codes for subjects, never names, and leave the fact out of the
  reason. A reason that repeats a text value or a quote is refused, but a short number is not noticed.
- **Forgetting reaches this file only.** Backups, copies, the [run history](history.md) and saved Supervisor runs are separate. So are
  traces a disk may keep of overwritten files. Use disk encryption, and apply the same rule to backups.
- **The file is not encrypted, and names are not checked.** Anyone who can open the file can read it. With real patients it is patient data.
- **Exact keys only.** There is no search by meaning: a "similar" fact could belong to another patient.
- **The server believes the source text.** Over MCP the agent sends the run and the sources, and the server checks one against the other.
  An agent that makes up a whole source can still save a fact from it. The source's fingerprint is kept with each quote, so it can be
  compared with the real document later.
- **A Supervisor does not use the memory by itself.**
