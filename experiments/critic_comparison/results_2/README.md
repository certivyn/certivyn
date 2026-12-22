# Second pilot (December 22, 2026): the comparison ended here

**3 of 20 runs were sent back. The rules needed at least 5, so the full comparison was not run. Whether the critic's report helps an agent
was not measured, and nothing is claimed about it.**

| | First pilot | Second pilot |
| --- | --- | --- |
| Criteria for each case | 8 | 25 |
| Sent back at the first try | 0 of 20 | 3 of 20 |
| Right decision at the first try | 20 of 20 | 20 of 20 |
| Right answers on single criteria | 160 of 160 | 500 of 500 |
| Cost | $0.0432 | $0.1555 |

Model: `claude-haiku-5-5`, effort `low`.

- All 3 runs were sent back for one quote that was not word for word: twice "any systemic antibiotic" for "a systemic antibiotic" in the
  protocol, once a quote that changed a capital letter. Their answers were right.
- None was sent back for correcting a typing mistake, which is what we had expected to happen. The model copied 129 quotes that had one.
- All 3 were fixed by both kinds of retry. In one of them the plain retry needed two tries and the critic retry one. Three cases cannot
  show a difference, or show that there is none.
- 16 of the 20 made-up patients were ineligible. That is chance: about half of the 400 cases planned for the full run were.

`pilot.jsonl` holds every run and `pilot_cost.jsonl` the cost of every call. To gate every saved run again, without a key and at no cost:

```
python experiments/critic_comparison/run.py plan
```

It says that 3 of 20 were sent back, and stops.
