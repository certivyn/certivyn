# Changelog

## 0.2.0 (in development)

- **Run history** (`ResultStore`, `--store`): decisions, reviews and each release report's summary numbers in one
  local SQLite file. Optional, no network calls, no patient identifiers taken from reports.
- **Tamper-evident**: every record is chained to the one before it. `verify-history` names the first record changed,
  deleted, added or moved; `--expect-head` also catches a history rewritten from end to end.
- **`history`, `compare`, `trend`** on the command line; `list_runs`, `compare_runs`, `get_metric_trend` in Python
  and over MCP, with `verify_history` (eleven MCP tools, all still read-only). A change is called better or worse only when
  the 95% intervals do not overlap.
- **`import-log`** brings in `--log` files from 0.1.
- `review` accepts `--store` instead of `--log`; one of them is required.
- Errors on the command line print one line and exit with 1.
- The gate decides exactly as in 0.1.0: the golden decisions were rewritten by the released 0.1.0 package, with
  version numbers left out, and this version still matches them byte for byte.

## 0.1.0 (2026-12-21)

The Measurement Gate, the first Certivyn release.

- **Run gate** (`gate_run`, `gate_runs`): decides one live agent run from Concordyn's `check_runs`
  issue codes: allow, refine or human review. Refinements are limited; issue codes the policy does not
  list go to a person.
- **Release gate** (`gate_release`, `gate_benchmark`): decides whether an agent version may be released
  from a Concordyn benchmark report. Rates and subgroup gaps are judged by their 95% intervals; small
  subgroups, warnings and data origin follow the policy.
- **Policies** in YAML, checked before use with every problem listed; fingerprinted by content.
- **Decisions and review records** (`GateDecision`, `ReviewRecord`), with reasons, fingerprints and
  plain-language explanations (`explain_decision`). No clock time in a decision: same input, same bytes.
- **Command line** (`certivyn`) with an append-only log, and an **MCP server** (`certivyn-mcp`) whose
  seven tools are labelled read-only and closed-world.
- Fails closed: every path the gate cannot judge ends in human review, each one tested.
- Reads only fields in Concordyn's gate contract; a test enforces it.
- Golden decision digests on Concordyn's reference runs, checked on Windows, macOS and Linux, Python
  3.11 to 3.13; a clean-install check of the built wheel.
