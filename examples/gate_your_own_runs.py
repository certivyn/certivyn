"""Gate your own agent runs with your own policy, without changing Certivyn's code.

Run:  python examples/gate_your_own_runs.py
It builds two small runs of a made-up discharge-summary agent, writes a policy as a plain dict, and gates
both. Replace the runs with your agent's real (synthetic or de-identified) runs and the policy with yours.
"""

from __future__ import annotations

from certivyn import explain_decision, gate_run, validate_policy

SOURCE = "Discharge criteria: oxygen saturation of at least 94% on room air for 24 hours."
QUOTE = "oxygen saturation of at least 94%"
QUOTE_START = SOURCE.index(QUOTE)  # positions are character offsets into the source text

POLICY = {
    "policy_id": "discharge-summary",
    "version": 1,
    "description": "A made-up example: the agent must read the vitals before it decides.",
    "run_gate": {
        "issue_outcomes": {"missing_check": "refine", "quote_not_found": "refine", "fact_mismatch": "human_review"},
        "unlisted_issue": "human_review",
        "max_refinements": 1,
        "check_settings": {"required_before": [
            {"action": {"effect": "decide"}, "requires": [{"tool_name": "get_vitals"}]}]},
    },
}


def run(record_id: str, read_vitals_first: bool) -> dict:
    vitals = {"step_id": "v", "action_type": "tool_call", "tool_name": "get_vitals", "effect": "read",
              "facts": {"patient_id": record_id}}
    decide = {"step_id": "d", "action_type": "decision", "effect": "decide", "label": "ready",
              "facts": {"patient_id": record_id},
              "citation_spans": [{"text": QUOTE, "source_id": "criteria",
                                  "start": QUOTE_START, "end": QUOTE_START + len(QUOTE)}]}
    return {"record_id": record_id, "trajectory": [vitals, decide] if read_vitals_first else [decide, vitals],
            "expected_facts": {"patient_id": record_id}}


def main() -> None:
    check = validate_policy(POLICY)
    assert check.ok, check.problems
    for r in (run("DEMO-1", True), run("DEMO-2", False)):
        decision = gate_run(r, POLICY, sources={"criteria": SOURCE})
        print(explain_decision(decision))


if __name__ == "__main__":
    main()
