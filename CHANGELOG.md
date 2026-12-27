# Changelog

## 0.4.1 (2026-12-27)

- The 13 links to the documentation and examples on the PyPI page work. They only worked on GitHub before. A test now checks this.
- The README says more clearly that it is not known yet whether the critic's advice improves agents.
- No code changed: every decision and the memory work as in 0.4.0.

## 0.4.0 (2026-12-23)

- **Memory** (`certivyn.memory`, `certivyn memory`): facts an agent may keep between runs. Each has an exact quote from its source and an
  end date. Only a run the gate allows, or a person approved, may save one. A read names one subject and a reason. Forgetting
  overwrites the text and spreads to facts built from it. A chained log records every use, never the fact itself.
- **Five memory tools over MCP**, only with API keys: `store_fact`, `retrieve_facts`, `get_provenance`, `forget`, `audit_retrievals`. New
  permissions `memory-read`, `memory-save` and `memory-forget`; one key cannot both save and forget. Keys made earlier keep working
  and cannot open the memory. The server's owner chooses the gate policy, and a person's approval must be in the run history.
- Facts can belong to a tenant (a team or site), and are never mixed.
- A memory file made with an unreleased 0.4 version from GitHub does not open: delete it and start a new one.
- The gate's decisions are unchanged.

## 0.3.1 (2026-12-23)

- **Changed decision: a policy that does not check subgroups no longer allows a report that has them.** It now goes to a
  person (`release:unchecked_subgroups`). Before, a policy with only an accuracy limit allowed a screener that was 95.7%
  accurate and missed all 132 eligible patients with obesity (found after a user's question). To keep the old behaviour, add
  `unchecked_subgroups: allow` to the policy, which puts that choice on record.
  Policies that set `max_subgroup_gap` decide exactly as before and keep their fingerprints; other release policies get
  a new fingerprint. Run gate decisions are unchanged.
- A ready-to-run example of the supervisor loop: `examples/supervisor_loop.py`.
- Docs: a person's reason needs at least 10 characters, and what happens if it is shorter.

## 0.3.0 (2026-12-22)

- **Supervisor** (`certivyn.orchestration`, optional install `certivyn[orchestration]`): one LangGraph workflow that runs
  agent, gate and critic until the gate allows the output or a named person decides. Retries follow the policy's
  `max_refinements`. A waiting run can be saved to a file and resumed after a restart.
- **Critic interface and `AttributionReport`**, with a built-in critic that follows rules and calls no model. Its advice
  has not been shown to improve agents: the planned comparison ended after two pilots, because too few runs were sent
  back to measure it. Rules, code and every run are in `experiments/critic_comparison/`.
- An agent cannot change what it is checked against, and a broken agent or critic goes to a person.
- LangSmith tracing is switched off during a run, whatever the environment says.
- **`critique_run`** gives the critic's report without the loop: in Python, over MCP, and as `certivyn critique`.
- The gate's decisions are unchanged.

## 0.2.0 (2026-12-21)

- **Run history** (`ResultStore`, `--store`): decisions, reviews and each release report's summary numbers in one
  local SQLite file. Optional, no network calls, no patient identifiers taken from reports.
- **Tamper-evident**: every record is chained to the one before it. `verify-history` names the first record changed,
  deleted, added or moved; `--expect-head` also catches a history rewritten from end to end.
- **`history`, `compare`, `trend`** on the command line; `list_runs`, `compare_runs`, `get_metric_trend` in Python
  and over MCP, with `verify_history`. A change is called better or worse only when
  the 95% intervals do not overlap.
- **Alerts** on release decisions: a limit broken (judged as the gate judges it), nearly used up (only if the policy
  sets the new optional `near_limit`), or clearly worse than last time. `alerts`, `list_alerts`. They never change a decision and are never sent anywhere.
- **API keys for the MCP server** (`certivyn keys`, `CERTIVYN_KEYS_FILE`): stored only as fingerprints, with read, save and
  review permissions and an optional tenant. No key can both save and review. A sign-on of your own can replace them.
- **Saving over MCP**, only with a key: `save_run`, `save_release`, `save_review`. The server makes the decision, and a
  review is signed by the key's holder. The other twelve tools stay read-only.
- **`export-history`** writes a JSON file that `verify-history --export` can check without the store.
- `certivyn-mcp` refuses to serve a history over HTTP without keys.
- The `mcp` extra needs FastMCP 2.14 or later; 2.10 no longer loads with current Pydantic.
- Saving from the command line needs a name (`--recorded-by`). The computer's login name is never stored.
- Guidance on how long to keep a history, in `docs/history.md`.
- A policy without `near_limit` keeps the fingerprint it had in 0.1.0.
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
