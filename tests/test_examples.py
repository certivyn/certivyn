"""Usable by others (success criterion 8): a new policy gates someone else's runs with no code change."""

import runpy

from tests.conftest import ROOT


def test_the_example_gates_its_own_runs(capsys):
    runpy.run_path(str(ROOT / "examples" / "gate_your_own_runs.py"), run_name="__main__")
    out = capsys.readouterr().out
    assert out.count("## Gate decision") == 2
    first, second = out.split("## Gate decision")[1:]
    assert first.startswith(": allow") and second.startswith(": refine")
    assert "issue:missing_check" in second
