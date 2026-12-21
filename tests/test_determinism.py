"""Reproducible (success criterion 1): the same runs and policy give byte-identical decisions. The golden
digests were written on one machine; CI recomputes them on Windows, macOS and Linux, Python 3.11 to 3.13."""

import json

import pytest

from scripts.make_golden import build, digest
from tests.conftest import GOLDEN


@pytest.fixture(scope="module")
def built():
    return build()


def test_decisions_match_the_golden_digests_byte_for_byte(built):
    expected = json.loads((GOLDEN / "digests.json").read_text(encoding="utf-8"))
    assert sorted(built) == sorted(expected)
    for name, lines in built.items():
        assert len(lines) == expected[name]["decisions"], name
        assert digest(lines) == expected[name]["sha256"], name


def test_release_decisions_match_the_golden_file(built):
    golden = (GOLDEN / "release_gate.all_reference_runs.jsonl").read_bytes().decode("utf-8").splitlines()
    assert built["release_gate.all_reference_runs"] == golden
