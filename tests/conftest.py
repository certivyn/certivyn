"""Shared helpers. Concordyn's reference packs come with the installed concordyn package."""

from __future__ import annotations

from pathlib import Path

import pytest
from concordyn.packs import FilesystemLoader

from certivyn.policies import EXAMPLES_DIR, load_policy

ROOT = Path(__file__).resolve().parents[1]
GOLDEN = ROOT / "tests" / "golden"

SCREENER = "eligibility-screener"
AGENT = "eligibility-agent"
TRAJECTORY_PACK = "eligibility-trajectory-synthetic-v1"
RECORDED_PACK = "protoscreen-agent-recorded-v1"
SCREENING_PACKS = ("eligibility-screening-synthetic-v1", "eligibility-screening-t2d-synthetic-v1")


def example(name: str):
    return load_policy(EXAMPLES_DIR / f"{name}.yaml")


def live_runs(records: list[dict]) -> list[dict]:
    """Pack records as a gate sees them live: the gold label is dropped; the gold rules and facts become the
    run's own rules and expected values (the same conversion Concordyn's tests use)."""
    return [{"record_id": r["record_id"], "trajectory": r["trajectory"], "final_output": r.get("final_output"),
             "citation_spans": r.get("citation_spans", []), "required_before": r["gold"].get("required_before"),
             "expected_facts": r["gold"].get("facts")} for r in records if r.get("trajectory")]


@pytest.fixture(scope="session")
def loader() -> FilesystemLoader:
    return FilesystemLoader()


@pytest.fixture(scope="session")
def reports(loader) -> dict[tuple[str, str], dict]:
    """Every reference run's Concordyn report, scored once."""
    out = {}
    for meta in loader.list_packs():
        pack = loader.load(meta.pack_id)
        for run_id in meta.runs:
            out[(meta.pack_id, run_id)] = pack.evaluate(run_id).model_dump(mode="json")
    return out


@pytest.fixture(scope="session")
def agent_runs(loader) -> dict[str, tuple[list[dict], dict]]:
    """Live runs and sources for each agent run set."""
    out = {}
    for pack_id, run_id in ((TRAJECTORY_PACK, "clean"), (TRAJECTORY_PACK, "planted_faults"),
                            (RECORDED_PACK, "claude-haiku-4-5")):
        pack = loader.load(pack_id)
        out[f"{pack_id}/{run_id}"] = (live_runs(pack.records(run_id)), pack.sources())
    return out
