# Orchestration

New in 0.3. Optional: `pip install "certivyn[orchestration]"` adds LangGraph. The gate works without it.

**To try it now:** copy [examples/supervisor_loop.py](https://github.com/certivyn/certivyn/blob/main/examples/supervisor_loop.py) and run it. It needs no API key and
no network.

The Supervisor runs the loop for you: the agent works, the gate checks, a critic says what to fix, and the agent tries
again. It ends when the gate allows the output, or when a named person decides.

```python
from certivyn.orchestration import Supervisor

def my_agent(request):
    # request.task is yours; on a retry, request.report says what to fix.
    return {"trajectory": [...], "final_output": {"label": "eligible"}}

with Supervisor(my_agent, "my-policy.yaml", checkpoints="runs.db") as supervisor:
    run = supervisor.start("SYN-1", {"question": "Is this patient eligible?"},
                           expected_facts={"egfr": 82}, sources={"protocol": protocol_text})
    if run.status == "waiting_for_person":
        run = supervisor.resume(run.thread_id, "reject", actor="Ann Reviewer", reason="Wrong eGFR at the decision.")
    print(run.status, run.output)
```

The agent is any Python function that takes a request and returns a run in Concordyn's format. Certivyn calls no model
itself.

## How a run ends

| Status | Meaning | `output` |
| --- | --- | --- |
| `allowed` | The gate allowed it | the run |
| `approved` | A named person allowed it, with a reason | the run |
| `rejected` | A named person rejected it | none |
| `waiting_for_person` | Saved and waiting for `resume()` | none |
| `unfinished` | Cut off, for example by a crash. `continue_run()` carries on | none |

**A person's reason must have at least 10 characters.** A shorter one, such as "misquoted", raises a `ValidationError`
("String should have at least 10 characters"), and the run keeps waiting, so you can call `resume()` again. The reason is
part of the record, so it should say why.

`output` is set only for `allowed` and `approved`. Every try is kept in `run.attempts` with its decision.

The number of retries is the policy's `max_refinements`; after that a person decides. A person can also answer
`refine`, which sends the run back once more with their reason as `request.reviewer_note`.

## The critic

After a `refine`, the critic writes an `AttributionReport`: the kind of error, the steps that show it, whether the agent
may fix it, and what to try. It is advice: nothing is applied automatically.

The built-in `RuleCritic` uses Concordyn's findings. It calls no model and always writes the same report for the same
run. It can only explain what Concordyn checks, so it says nothing about whether the answer itself is right.

Any object with a `name` and a `critique` method can replace it. A report about another decision, or one that points to
steps the run does not have, is refused and the run goes to a person. `critic=None` retries without advice.

**This advice has not been shown to make agents better.** We tried to measure it, but too few runs were sent back to
compare anything. The rules and every run are in [the experiment](https://github.com/certivyn/certivyn/tree/main/experiments/critic_comparison).

The report also works without the loop, in Python (`critique_run`), over MCP (`critique_run`) and from the command line:

```
certivyn critique runs.jsonl --policy my-policy.yaml --source protocol=protocol.txt --explain
```

## What the loop guarantees

- **An agent cannot choose its own checks.** The record ID, expected facts and required checks come from `start()`.
  If the agent returns its own, they are dropped.
- **Anything broken goes to a person:** an agent that fails or returns nonsense, or a critic that fails.
- **Decisions are recorded first.** With `store="history.db"` and `recorded_by`, each decision is in the
  [run history](history.md) before anything acts on it. If it cannot be recorded, the run stops unfinished.
- **Nothing is sent.** LangGraph can send traces to LangSmith when an environment variable is set. The Supervisor switches that
  off for the whole run, including inside your agent.

## Good to know

- **The checkpoint file holds everything:** the task, the sources and every try. With real patients it is patient data.
  Protect it as you would the [run history](history.md), and give it a retention rule.
- **A step that was cut off runs again.** After a crash your agent may be called twice for the same try, and a decision can
  appear twice in the history. Do not let an agent do something that must happen only once.
- **Without `checkpoints`,** a waiting run is lost when the program ends.
- **Names are not checked.** `actor` is whoever the caller says. To tie reviews to a key, see [access.md](access.md).
- **Use one program at a time per run.** Two people answering the same run at the same moment is not guarded against.
- **The loop is Python only,** because it calls your agent's code. The critic's report also works on its own.
