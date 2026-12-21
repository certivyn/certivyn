# MCP tools

Start the server with `certivyn-mcp` (stdio; set `MCP_TRANSPORT` for another transport). Every tool is
labelled read-only, not destructive, idempotent and closed-world: it computes and returns, contacts no
outside service, and stores or sends nothing. Keeping decisions and reviews is the caller's job.

| Tool | Input | Returns |
| --- | --- | --- |
| `list_policies` | none | Policies available by name: the bundled examples and any in `CERTIVYN_POLICY_DIR` |
| `validate_policy` | `policy` | `ok` and every problem |
| `gate_run` | `run`, `policy`, `sources?`, `attempt?` | one `GateDecision` |
| `gate_runs` | `runs`, `policy`, `sources?`, `attempts?` | one `GateDecision` per run, in order |
| `gate_release` | `policy` and either `report`, or `pack_id` + `run_id` | one `GateDecision` |
| `record_review` | `decision`, `outcome`, `actor`, `reason` | one `ReviewRecord` |
| `explain_decision` | `decision` | the decision in plain words (Markdown) |

`policy` is either a policy object or the name of one from `list_policies`. A bad policy is refused
with every problem in the error. A bad run is not an error: it becomes a human-review decision.
