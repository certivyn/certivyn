"""Contract only (success criterion 7): the gate reads only fields in Concordyn's gate contract.

Every read goes through ContractReader, which records its contract path. This test gates every reference
run, in both gates, and fails if any path read is not in the contract.
"""

import certivyn.gate.release_gate as release_module
import certivyn.gate.run_gate as run_module
import certivyn.orchestration.critic as critic_module
import certivyn.storage.measurements as measurements_module
from certivyn import gate_release, gate_runs
from certivyn.gate.contract import CHECK_RUNS_FIELDS, ContractReader, allowed_report_paths
from tests.conftest import AGENT, SCREENER, TRAJECTORY_PACK, example

USED: set[str] = set()


class Recording(ContractReader):
    def get(self, obj, keys, template, *, required=True):
        USED.add(template)
        return super().get(obj, keys, template, required=required)


def test_the_release_gate_reads_only_contract_fields(reports, monkeypatch):
    monkeypatch.setattr(release_module, "ContractReader", Recording)
    USED.clear()
    for (pack, run), report in reports.items():
        for name in (AGENT, SCREENER):
            gate_release(report, example(name))
    assert USED, "nothing was read"
    assert USED <= allowed_report_paths(), sorted(USED - allowed_report_paths())


def test_stored_measurements_read_only_contract_fields(reports, monkeypatch):
    monkeypatch.setattr(measurements_module, "ContractReader", Recording)
    USED.clear()
    for report in reports.values():
        assert measurements_module.measurements_from_report(report)
    assert USED and USED <= allowed_report_paths(), sorted(USED - allowed_report_paths())


def test_the_run_gate_reads_only_contract_fields(agent_runs, monkeypatch):
    monkeypatch.setattr(run_module, "ContractReader", Recording)
    USED.clear()
    for runs, sources in agent_runs.values():
        gate_runs(runs, example(AGENT), sources=sources)
    assert USED <= CHECK_RUNS_FIELDS, sorted(USED - CHECK_RUNS_FIELDS)
    # The planted pack exercises every issue code, so every evidence path was read.
    assert {"runs[].issues[]", "runs[].facts[].status", "runs[].failed_steps[]",
            "runs[].checks_before_acting.steps[].missing[]", "runs[].quotes[].status"} <= USED


def test_the_critic_reads_only_contract_fields(agent_runs, monkeypatch):
    monkeypatch.setattr(critic_module, "ContractReader", Recording)
    USED.clear()
    policy = example(AGENT)
    for runs, sources in agent_runs.values():
        for run, decision in zip(runs, gate_runs(runs, policy, sources=sources)):
            critic_module.RuleCritic().critique(run, decision, policy=policy, sources=sources)
    assert USED and USED <= CHECK_RUNS_FIELDS, sorted(USED - CHECK_RUNS_FIELDS)


def test_the_planted_pack_covers_every_issue_code(agent_runs):
    from concordyn import check_runs
    from concordyn.schemas.checks import ISSUE_CODES

    runs, sources = agent_runs[f"{TRAJECTORY_PACK}/planted_faults"]
    seen = {code for r in check_runs(runs, sources=sources).runs for code in r.issues}
    missing = set(ISSUE_CODES) - seen
    # Codes the pack never plants are tested directly in test_run_gate.py.
    assert seen and missing <= {"no_decision", "fact_not_stated", "quote_unverifiable", "quote_offset_mismatch"}
