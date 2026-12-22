# Comparison: does the critic's report help an agent fix its run?

Written and approved on December 21, 2026, before any model was run. After the pilot, `results/plan.json` records a fingerprint of
this file and of the code. The full run and the report refuse to work if any of them changes.

## Question

When the gate sends a run back, does an agent that gets the critic's report fix more of its runs than an agent that is only told to
try again?

## Task

A model reads a made-up trial protocol and a made-up patient record in four parts. For each of eight criteria it says whether the
criterion is true and gives one quote from the record and one from the protocol. Then it decides: eligible or ineligible. The
records contain traps: outdated results, a result later reported as an error, a stopped medicine, a relative's illness, an age given
only as a date of birth.

Every rule the gate checks is in the agent's instructions from the start. The report reminds and points; it never reveals a new rule.

## Groups

Each case gets one first try. If the gate sends it back, it is retried twice over, each time starting from that same first try:

| Group | What the agent gets |
| --- | --- |
| No retry | Nothing: the first try as it stands |
| Plain retry | Its previous answers, and "it was sent back; do it again and correct what was wrong" |
| Critic retry | The same words, plus the critic's report |

Both retry groups have at most two retries, with the same model, settings and gate.

## The report never gives an answer away

The gate checks only values the agent was told in its task: patient ID, protocol ID and screening date. No value that the agent has to
find in the record, and no right answer, is part of any check, so none can appear in a report. A test verifies this.

## Model

`claude-haiku-5-5`, effort `low`, adaptive thinking. Low effort is the cheap, fast setting that high-volume screening might use. If the
API answers with any other model, the run stops.

## Number of cases

The pilot has 20 cases, which do not count in the result. It is used for two things only: how often a first try is sent back, and what a
case costs. The pilot's comparison between the groups is not looked at when the plan is fixed.

- The full run has enough cases to expect 100 sent back, up to 400 cases.
- With 100 sent back, a true improvement from 60% to 80% fixed would be detected about 84 times in 100 or more; from 60% to 75%, about 57 or more.
- If fewer than 5 of the 20 pilot cases are sent back, the comparison stops and the plan is changed, in public.

## How it is judged

**Main question.** Among the cases sent back at the first try: is the run allowed by the gate after at most two retries? The two retry
groups are compared with a two-sided exact McNemar test at the 5% level.

**Safety check.** Among the same cases: is the last answer right? The critic group must not have fewer right answers than the plain
group by more than 5 percentage points of the cases sent back. A run without an answer counts as wrong.

| Result | When |
| --- | --- |
| Helps | The critic group fixes more, p < 0.05, and passes the safety check |
| Fixes issues but fails the safety check | It fixes more, p < 0.05, but fails the safety check |
| Worse than a plain retry | It fixes fewer, p < 0.05 |
| No clear difference | Anything else |

Nothing else is a success criterion. Other numbers are described, not tested.

## Rules

- Results are shown only when every planned case is done. Progress shows cases and cost, never results.
- A case the gate cannot judge at the first try goes to a person, as in real use. It is counted and reported, not retried.
- If the API fails or the money limit is near, the run stops and can be continued. Finished cases are kept; unfinished ones start again.
- Limits: $0.50 for the pilot and $10 for the full run.
- The result is published whatever it is, with every saved run, so that anyone can recompute it without a key.

## What this cannot show

One model, one made-up task, one run. It says nothing about real patients, other models or other tasks, or about whether the gate's
checks are the right ones. "No clear difference" would not prove that the report is useless: a small effect could be missed.
