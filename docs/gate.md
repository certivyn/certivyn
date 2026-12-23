# How the gate decides

Certivyn has two gates. Both read Concordyn's output through its
[gate contract](https://github.com/certivyn/concordyn/blob/main/docs/gate_contract.md) only, apply the
policy, and return a `GateDecision` with every reason.

## Run gate: may this one output be used?

1. Concordyn's `check_runs` measures the run. It needs no gold label: it checks that required steps came
   before a decision or write, that the values the run was given (patient, protocol, lab results) are
   still right at the decision, that quotes are real, and that the run stopped after a failed step.
2. Each issue code is mapped to an outcome by the policy's `issue_outcomes`. A code the policy does not
   list, including codes added to Concordyn later, gets `unlisted_issue`, which can be `refine` or
   `human_review` but never `allow`.
3. A run with no issues is allowed. A run whose decision is in `always_review_labels` goes to a person.
4. **A person outranks a retry:** if any issue says human review, the run goes to a person, even when
   other issues could be fixed by the agent.
5. **Refinements are limited.** `attempt` is 1 for the first try. When the outcome would be refine and
   `attempt` is more than `max_refinements`, the run goes to a person instead.

When a run is sent back, the decision's reasons (issue codes and the steps they point to) are the
agent's feedback. The run gate checks process, not correctness: a run can pass every check and still
reach a wrong decision. That is what the release gate is for.

## Release gate: is this agent version fit to run?

The input is a Concordyn benchmark report, made with gold labels. Each rule the policy sets is checked:

| Rule | Read from the report | How it is judged |
| --- | --- | --- |
| `min_coverage`, `min_accuracy` | `coverage.coverage`, `overall.accuracy` | 95% interval, minimum |
| `max_fnr`, `max_fpr` | `overall.fnr`, `overall.fpr` | 95% interval, maximum |
| `max_subgroup_gap.<metric>` | `equity.columns[].max_gaps[]` | the gap's 95% interval, maximum |
| `sparse_subgroup` | `equity...metrics[].compared` | groups too small to compare: `human_review` (default) or `allow` |
| `unchecked_subgroups` | `equity.columns[]` | the report has subgroups but the policy sets no `max_subgroup_gap`: `human_review` (default, since 0.3.1) or `allow` |
| `max_ece` | `calibration.ece` | point value: the contract gives no interval yet |
| `max_silent_failures` | `silent_failures.n_silent` | count |
| `min_checks_before_acting` | `trajectory.verification.rate` | 95% interval, minimum |
| `min_facts_at_decision` | `trajectory.persistence.at_decision` | 95% interval, minimum |
| `max_runs_decided_after_error` | `trajectory.errors.n_runs_decided_after_error` | count |
| `allowed_data_origins` | `provenance.data_origin` | listed origins allow; others go to a person |
| `review_on_warnings` | `warnings[].code` | a listed warning goes to a person |

### Judging a rate by its interval

For a maximum: the whole interval at or under the limit allows; the whole interval over it refines; an
interval that straddles the limit goes to a person, because the data cannot settle it. A minimum is the
mirror image. A rate that cannot be computed (nothing to divide by) goes to a person.

A limit of exactly 1 for a minimum, or 0 for a maximum, means *every* case or *none*. No interval can
prove a rate is exactly 1, so these limits are checked on the count: 1000 of 1000 allows, 999 does not.

### Combining reasons

**A clear failure comes first:** if any rule refines, the version must be fixed before anyone reviews
the rest. Otherwise any human-review reason sends it to a person. Only a report where every rule allows
is allowed.

## Failing closed

Each of these ends in human review, never in allow, and each is tested:

- a run or report Concordyn cannot read (`input:invalid`), or an error while measuring (`input:error`);
- a contract field that is missing or has the wrong shape (`contract:missing_field`);
- an issue code the policy does not list;
- a subgroup too small to compare (unless the policy says `sparse_subgroup: allow`);
- a report with subgroups under a policy that sets no subgroup limit (unless it says `unchecked_subgroups: allow`);
- an interval that straddles a limit, or a rate that cannot be computed;
- agent-step rules on a report with no agent steps; calibration rules with no confidences.

## Reproducibility

A decision is a pure function of its inputs: the same run or report and the same policy give the same
bytes on every operating system. Its `decision_id` is a fingerprint of the kind, subject, attempt,
policy fingerprint and input fingerprint. Decisions hold no clock time; the command line's `--log`
writes one line per record with `logged_at`, and only ever appends. `tests/golden/` holds digests of
every decision on Concordyn's reference runs, recomputed in CI on Windows, macOS and Linux.
