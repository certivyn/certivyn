"""Memory, start to finish: save a fact with its source, build on it, read it, correct it, forget it.

Run:  python memory.py
No API key, no network, made-up data. The memory is a temporary file that is deleted at the end.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from certivyn.memory import MemoryRefused, MemoryStore

LABS = {"labs": "12 Mar 2026: eGFR 61 mL/min. 20 Mar 2026: eGFR 58 mL/min."}
KEEP = {"policy_id": "memory-example", "version": 1, "retention_days": 90}
GATE = {"policy_id": "gate-example", "version": 1, "run_gate": {"issue_outcomes": {"quote_not_found": "refine"}, "unlisted_issue": "human_review"}}


def run(quote: str) -> dict:
    """One made-up agent run about patient SYN-1, with one quote as its evidence."""
    return {"record_id": "SYN-1", "trajectory": [{"step_id": "decide", "action_type": "decision", "effect": "decide", "label": "eligible",
                                                  "citation_spans": [{"text": quote, "source_id": "labs"}]}]}


def main() -> None:
    with tempfile.TemporaryDirectory() as folder, MemoryStore(Path(folder) / "memory.db", KEEP) as memory:
        def save(key, value, quote, **more):
            fact = {"subject_id": "SYN-1", "key": key, "value": value, "quotes": [{"source_id": "labs", "text": quote}], **more}
            return memory.save(fact, run=run("eGFR 61 mL/min"), gate_policy=GATE, sources=LABS, recorded_by="example-agent")

        def read():
            found = memory.retrieve("SYN-1", reason="Showing the example", actor="example-agent")
            print("  the agent reads:", {f.key: f.value for f in found.facts}, f"({found.outdated} outdated)")

        print("1. Save a fact, and one built from it")
        first = save("egfr", 61, "eGFR 61 mL/min")
        save("kidney_ok", True, "eGFR 61 mL/min", derived_from=[first.fact_id])
        read()

        print("2. A quote that is not in the source is refused")
        try:
            save("potassium", 4.1, "potassium 4.1")
        except MemoryRefused as refused:
            print(f"  {refused}")

        print("3. A newer result replaces the old one. What was built on the old one is outdated too")
        second = save("egfr", 58, "eGFR 58 mL/min", replaces=first.fact_id)
        read()

        print("4. Forget the old result: what was built from it goes too")
        gone = memory.forget(first.fact_id, reason="No longer needed for the study", actor="Ann Reviewer")
        print(f"  {len(gone.fact_ids)} facts removed; the newer one is still here: {second.fact_id not in gone.fact_ids}")

        print("5. The log knows who did what, never the fact")
        for entry in reversed(memory.log()):
            print(f"  {entry.seq}. {entry.type} by {entry.actor}")
        print(f"  intact: {memory.verify().ok}")


if __name__ == "__main__":
    main()
