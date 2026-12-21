# Changelog

## 0.1.0 (in development)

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
