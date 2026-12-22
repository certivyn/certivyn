# First pilot (December 21, 2026)

20 made-up cases with the first, easier version of the task. The gate allowed all 20 at the first try, all 20 decisions were right, and so
were all 160 answers on single criteria. It cost $0.0432. No run was sent back, so no retry was run: **this pilot says nothing about whether
the critic helps.** The rules stopped the comparison, and the task was changed once: see [PROTOCOL.md](../PROTOCOL.md).

`pilot.jsonl` holds every run and `pilot_cost.jsonl` the cost of every call. To check them again, without a key, use the code they were made
with (commit `6c92d68`), with these two files in its `experiments/critic_comparison/results/` folder:

```
python experiments/critic_comparison/run.py plan
```

It gates every saved run again, says that 0 of 20 were sent back, and stops.
