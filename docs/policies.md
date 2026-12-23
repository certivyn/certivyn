# Policy reference

A policy is a YAML file (or the same structure as a dict). Unknown keys are refused, so a misspelt rule
can never be silently ignored. `certivyn validate-policy policy.yaml` lists every problem at once.

```yaml
policy_id: my-policy        # lower case, digits, . _ -
version: 1                  # change any threshold -> new version
description: optional text

run_gate:                   # optional; needed for gate_run / gate-runs
  issue_outcomes:           # Concordyn issue code -> allow | refine | human_review
    missing_check: refine
    fact_changed: human_review
  unlisted_issue: human_review   # refine | human_review (never allow)
  max_refinements: 2
  always_review_labels: [ineligible]
  check_settings:           # passed to Concordyn's check_runs
    required_before:
      - action: {effect: decide}
        requires: [{tool_name: screen_patient}]
    fact_abs_tolerance: 0.0

release_gate:               # optional; needed for gate_release / gate-release
  min_coverage: 0.95
  min_accuracy: 0.90
  max_fnr: 0.10
  max_fpr: 0.10
  max_subgroup_gap: {fnr: 0.10, fpr: 0.10, accuracy: 0.10, verification: 0.10}
  sparse_subgroup: human_review  # or allow
  # unchecked_subgroups: allow   # new in 0.3.1: only for a policy with no max_subgroup_gap. Left out, a report that has
                                 # subgroups goes to a person, because this policy would not see a failed group
  max_ece: 0.10
  max_silent_failures: 0
  min_checks_before_acting: 1.0
  min_facts_at_decision: 1.0
  max_runs_decided_after_error: 0
  allowed_data_origins: [synthetic]
  review_on_warnings: [no_gold, missing_predictions]
  near_limit: 0.8           # optional, new in 0.2: alerts only, never changes a decision
```

`near_limit: 0.8` means "warn when 80% of the room to a limit is used" ([history.md](history.md)). Leave it out for no
such alerts. Setting it changes the policy, so give the policy a new version; a policy without it keeps the
fingerprint it had in 0.1.

A policy needs at least one gate, and a `release_gate` needs at least one rule. Rates and limits are
fractions from 0 to 1. Issue codes are checked against the installed Concordyn's codes, and warning
codes against the gate contract's list.

The policy's fingerprint (`policy_sha256`) covers its content with defaults filled in, not its layout
or comments, so reformatting a file does not change it but changing any value does.

The two example policies ship inside the package (`certivyn policies` lists them). Their numbers are
illustrations, not recommendations: each deployment sets and justifies its own thresholds.
