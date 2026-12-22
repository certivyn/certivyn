# MCP tools

Start the server with `certivyn-mcp` (stdio; set `MCP_TRANSPORT` for another transport). Every gate and history
tool is labelled read-only, not destructive, idempotent and closed-world: it computes and returns, contacts no
outside service, and stores or sends nothing. Keeping decisions and reviews is the caller's job (from Python
or the command line: [history.md](history.md)).

| Tool | Input | Returns |
| --- | --- | --- |
| `list_policies` | none | Policies available by name: the bundled examples and any in `CERTIVYN_POLICY_DIR` |
| `validate_policy` | `policy` | `ok` and every problem |
| `gate_run` | `run`, `policy`, `sources?`, `attempt?` | one `GateDecision` |
| `gate_runs` | `runs`, `policy`, `sources?`, `attempts?` | one `GateDecision` per run, in order |
| `gate_release` | `policy` and either `report`, or `pack_id` + `run_id` | one `GateDecision` |
| `record_review` | `decision`, `outcome`, `actor`, `reason` | one `ReviewRecord` |
| `explain_decision` | `decision` | the decision in plain words (Markdown) |
| `critique_run` (new in 0.3, in development) | `run`, `policy`, `sources?`, `attempt?` | one `AttributionReport`: what to fix |

New in 0.2. These read the run history that `CERTIVYN_STORE` names, and never write to it:

| Tool | Input | Returns |
| --- | --- | --- |
| `list_runs` | `kind?`, `outcome?`, `subject_id?`, `policy_id?`, `project_id?`, `tenant_id?`, `since?`, `until?`, `limit?` | stored decisions, newest first, with outcome counts and the latest review |
| `compare_runs` | `first`, `second` (entry number or subject), `project_id?`, `tenant_id?` | rules and measures that changed, with cautions |
| `get_metric_trend` | `metric`, `subject_id?`, `policy_id?`, `project_id?`, `tenant_id?` | one measure over time |
| `list_alerts` | `kind?`, `metric?`, `project_id?`, `tenant_id?`, `since?`, `until?`, `limit?` | stored alerts, newest first |
| `verify_history` | `expected_head?` | whether any stored record was changed or deleted |

Without keys, `project_id` and `tenant_id` are only filters: any client can read the whole history.

These three exist only when API keys are set ([access.md](access.md)). They are labelled as changing something, but
not destructive: they add to the history and cannot edit or delete.

| Tool | Input | Returns |
| --- | --- | --- |
| `save_run` | `run`, `policy`, `sources?`, `attempt?`, `project_id?`, `tenant_id?` | the saved entry with its `GateDecision` |
| `save_release` | `report`, `policy`, `subject_id`, `project_id?`, `tenant_id?` | the saved entry, with numbers and alerts |
| `save_review` | `decision_id`, `outcome`, `reason` | the saved entry with its `ReviewRecord`, signed by the key's holder |

`policy` is either a policy object or the name of one from `list_policies`. A bad policy is refused
with every problem in the error. A bad run is not an error: it becomes a human-review decision.
