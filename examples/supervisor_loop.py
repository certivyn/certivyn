"""The supervisor loop, start to finish: an agent works, the gate checks, the critic says what to fix, the agent tries again.

Run:  pip install "certivyn[orchestration]"
      python supervisor_loop.py
No API key, no network, made-up data. The "agent" is a plain function, so you can see what goes in and out. To use your
own, replace `careful_agent` with a function that calls your agent and returns its steps in the same form.
"""

from __future__ import annotations

from certivyn.orchestration import AgentRequest, Supervisor

SOURCES = {"labs": "12 Mar 2026: eGFR 82 mL/min/1.73 m2. Reviewed by the laboratory."}

POLICY = {
    "policy_id": "supervisor-loop-example",
    "version": 1,
    "run_gate": {
        "issue_outcomes": {"quote_not_found": "refine"},  # a made-up quote goes back to the agent
        "unlisted_issue": "human_review",                 # anything else goes to a person
        "max_refinements": 2,                             # after two retries, a person decides
    },
}


def answer(quote: str) -> dict:
    """One agent run: a single decision that quotes its evidence."""
    return {"trajectory": [{"step_id": "decide", "action_type": "decision", "effect": "decide", "label": "eligible",
                            "citation_spans": [{"text": quote, "source_id": "labs"}]}]}


def careful_agent(request: AgentRequest) -> dict:
    """Misquotes at first, then follows the critic's report."""
    if request.report is None:
        return answer("the eGFR was 82")
    for finding in request.report.findings:
        print(f"  the critic says: {finding.suggested_fix}")
    return answer("eGFR 82 mL/min/1.73 m2")


def stubborn_agent(request: AgentRequest) -> dict:
    """Never fixes its quote, so a person has to decide."""
    return answer("the eGFR was 82")


def main() -> None:
    print("1. An agent that fixes its mistake")
    with Supervisor(careful_agent, POLICY) as supervisor:
        run = supervisor.start("DEMO-1", {"question": "Is this patient eligible?"}, sources=SOURCES)
        print(f"  {run.status} after {len(run.attempts)} tries")

    print("2. An agent that does not")
    # Give Supervisor checkpoints="runs.db" to keep a waiting run after the program ends.
    with Supervisor(stubborn_agent, POLICY) as supervisor:
        run = supervisor.start("DEMO-2", {"question": "Is this patient eligible?"}, sources=SOURCES)
        print(f"  {run.status} after {len(run.attempts)} tries")
        # A real person answers here. The reason needs at least 10 characters.
        run = supervisor.resume(run.thread_id, "reject", actor="Ann Reviewer", reason="The quote is not in the lab record.")
        print(f"  {run.status} by {run.attempts[-1].review.actor}; output: {run.output}")


if __name__ == "__main__":
    main()
