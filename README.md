# Certivyn

[![tests](https://github.com/certivyn/certivyn/actions/workflows/tests.yml/badge.svg)](https://github.com/certivyn/certivyn/actions/workflows/tests.yml)
[![PyPI](https://img.shields.io/pypi/v/certivyn)](https://pypi.org/project/certivyn/)

**The Measurement Gate for clinical AI agents.** Certivyn decides, with a recorded reason, whether an
agent's output may be used (**allow**), should go back to the agent (**refine**), or must go to a
person (**human review**). It builds on [Concordyn](https://github.com/certivyn/concordyn), which
measures; Certivyn holds the thresholds and makes the decision.

Release 0.4.1 · Apache 2.0 · Python 3.11+ · Synthetic data only in this repository ·
Not for clinical use

## Why

In a synthetic benchmark, a diabetes trial screener is 96% accurate and still turns away every eligible
patient with obesity. Concordyn shows that. Certivyn stops that screener from going live, and says why:

```
certivyn gate-release --pack eligibility-screening-t2d-synthetic-v1 template --policy eligibility-screener
```

| Result | Rule | Observed | Limit |
| --- | --- | --- | --- |
| fix | `release:max_fnr` | false-negative rate 0.562 (95% CI 0.501 to 0.621; 145/258) | at most 0.100 |
| fix | `release:max_subgroup_gap.fnr` | obesity_flag: yes vs no, difference 0.897 (95% CI 0.826 to 0.939) | at most 0.100 |
| fix | `release:max_silent_failures` | 151 confident wrong answer(s) | at most 0 |
| person | `release:sparse_subgroup.fnr` | race_ethnicity: too few to compare: Asian, Black, Other | |

*An excerpt: the full decision lists every rule checked. "fix" means refine, "person" means human review.*

## Two gates

| | Run gate | Release gate |
| --- | --- | --- |
| Question | May this one output be used? | Is this agent version fit to run? |
| When | Every live run, before its output is used | Before an agent version goes live |
| Evidence | Concordyn `check_runs`: checks before acting, facts kept, quotes real, failed steps. No gold label needed | A Concordyn benchmark report: coverage, error rates, subgroup gaps, calibration, silent failures |
| Outcome | allow, refine, human review | allow, refine (fix first), human review |

How decisions are made:

- **Thresholds respect uncertainty.** A rate is judged by its 95% interval: wholly on the safe side
  allows, wholly on the wrong side refines, straddling the limit goes to a person.
- **It fails closed.** Bad input, a measurement error, a missing field, an issue code the policy does
  not list, or a subgroup too small to compare: all go to human review. Nothing is allowed by default.
- **Every decision explains itself.** Each reason carries what was observed and the limit; each decision
  carries fingerprints of the exact policy and input.
- **Same input, same decision, byte for byte,** on Windows, macOS and Linux. Decisions hold no clock
  time; the command line records the time in its log.

Details: [docs/gate.md](https://github.com/certivyn/certivyn/blob/main/docs/gate.md).

## Try it

Install it from PyPI (Concordyn comes with it):

```
pip install "certivyn[mcp]"
certivyn policies
certivyn gate-release --pack eligibility-screening-t2d-synthetic-v1 template --policy eligibility-screener --explain
```

Gate live agent runs (one JSON run per line) and keep an append-only log:

```
certivyn gate-runs runs.jsonl --policy eligibility-agent --source protocol=protocol.txt --log gate.log.jsonl
certivyn review decision.json --outcome reject --actor "Your Name" --reason "Wrong eGFR at the decision." --log gate.log.jsonl
```

From Python:

```python
from certivyn import gate_run, explain_decision

decision = gate_run(run, "path/to/policy.yaml", sources={"protocol": protocol_text})
print(decision.outcome)            # allow, refine or human_review
print(explain_decision(decision))  # the reasons, in plain words
```

Your own runs with your own policy, end to end: [examples/gate_your_own_runs.py](https://github.com/certivyn/certivyn/blob/main/examples/gate_your_own_runs.py).

From an MCP client: run `certivyn-mcp`. Seven gate tools (`gate_run`, `gate_runs`, `gate_release`,
`record_review`, `explain_decision`, `list_policies`, `validate_policy`), all labelled read-only:
they compute and return, and store or send nothing. See [docs/mcp_tools.md](https://github.com/certivyn/certivyn/blob/main/docs/mcp_tools.md).

### Run history (new in 0.2)

Add `--store` to keep
decisions, reviews and summary numbers in one local file, then ask what changed and whether the record is intact:

```
certivyn gate-release --pack eligibility-screening-t2d-synthetic-v1 template --policy eligibility-screener --subject v1 --store history.db --recorded-by "Your Name"
certivyn gate-release --pack eligibility-screening-t2d-synthetic-v1 precise --policy eligibility-screener --subject v2 --store history.db --recorded-by "Your Name"
certivyn compare v1 v2 --store history.db
certivyn trend gap.fnr.obesity_flag --store history.db
certivyn alerts --store history.db
certivyn verify-history --store history.db
certivyn export-history --store history.db --out audit.json
```

Each record is chained to the one before it, so a changed or deleted record shows. What that can and cannot prove:
[docs/history.md](https://github.com/certivyn/certivyn/blob/main/docs/history.md). API keys let agents save, and people review, over MCP:
[docs/access.md](https://github.com/certivyn/certivyn/blob/main/docs/access.md).

### Orchestration (new in 0.3)

`pip install "certivyn[orchestration]"`. A `Supervisor` runs the loop: your agent works, the gate checks, a critic says what to
fix, and the agent tries again, until the gate allows the output or a named person decides.
[docs/orchestration.md](https://github.com/certivyn/certivyn/blob/main/docs/orchestration.md). To try it: [examples/supervisor_loop.py](https://github.com/certivyn/certivyn/blob/main/examples/supervisor_loop.py), ready to run.

The critic says what the gate found and where. Whether its advice improves agents is **not known yet**: in two pilots, too
few runs were sent back to tell. [The rules and every run](https://github.com/certivyn/certivyn/blob/main/experiments/critic_comparison/README.md).

### Memory (new in 0.4)

An agent can remember facts between runs, each with the exact words it came from and an end date. Only runs the gate
allows, or a person approved, may save one. Forgetting removes the text, and a log keeps who saved, read or removed what, without
the fact itself. Agents can use it over MCP with an API key; a key that saves can never forget.
[docs/memory.md](https://github.com/certivyn/certivyn/blob/main/docs/memory.md). To try it: [examples/memory.py](https://github.com/certivyn/certivyn/blob/main/examples/memory.py).

## Policies

Every threshold lives in a YAML policy that people can read, review and version. A bad policy is
refused before any run is gated, with every problem listed. Two examples ship with the package:
`eligibility-screener` (release gate for final-answer screeners) and `eligibility-agent` (both gates
for screening agents). Their numbers are illustrations: set and justify your own.
Reference: [docs/policies.md](https://github.com/certivyn/certivyn/blob/main/docs/policies.md).

## Tested

- On Concordyn's reference runs: all 500 clean agent runs allowed; all 85 runs with planted faults
  kept from allow (50 sent back, 35 to a person); all 150 recorded real-model runs allowed. Both
  template screeners must be fixed; the precise screeners go to a person only where subgroups are too
  small to compare.
- Golden decisions compared byte for byte on Windows, macOS and Linux, Python 3.11 to 3.13.
- The gate reads only fields in [Concordyn's gate contract](https://github.com/certivyn/concordyn/blob/main/docs/gate_contract.md);
  a test fails if it reads anything else.
- Every failure path is tested to end in human review. No network calls or model clients in
  the core, and it needs no API key to run. Keys for the optional MCP access control are stored only as
  fingerprints.

## What's open

Certivyn's core is Apache 2.0, and the measurement and decision logic stay open so anyone can check
how a decision was made. Hosted and enterprise features may come later, in separate repositories;
nothing moves from open to paid. [docs/whats_open.md](https://github.com/certivyn/certivyn/blob/main/docs/whats_open.md).

## Limits

The gate is only as good as its policy and its gold labels: Concordyn measures agreement with gold
labels, not clinical truth. The run gate checks process, not correctness. Free-text reasoning is not
judged. Certivyn does not replace clinical validation, regulatory review or human oversight.
[docs/limitations.md](https://github.com/certivyn/certivyn/blob/main/docs/limitations.md).

## Part of Certivyn

[ProtoScreen](https://github.com/certivyn/protoscreen) showed the problem on one task.
[Concordyn](https://github.com/certivyn/concordyn) measures it
([live demo](https://concordyn.streamlit.app)). Certivyn turns measurements into decisions. Next
releases: domain modules (0.5).

Maintainer: Emmanuel Fle Chea ([LinkedIn](https://www.linkedin.com/in/emmanuel-fle-chea) ·
[X](https://x.com/EmmanuelFleChea)). Issues and feedback welcome.
