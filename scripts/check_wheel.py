"""Run from outside the repository against an installed wheel: the example policies ship with the
package, the gate works on Concordyn's bundled packs, and the command line is installed."""

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import certivyn
from certivyn import gate_benchmark, load_policy
from certivyn.policies import list_example_policies

here = Path(certivyn.__file__).resolve()
assert "site-packages" in str(here), f"not the installed package: {here}"
names = sorted(load_policy(p).policy_id for p in list_example_policies())
assert names == ["eligibility-agent", "eligibility-screener"], names
d = gate_benchmark("eligibility-screening-t2d-synthetic-v1", "template", load_policy(list_example_policies()[1]))
assert d.outcome == "refine", d.outcome
with tempfile.TemporaryDirectory() as tmp:
    with certivyn.ResultStore(Path(tmp) / "history.db") as store:
        store.record_decision(d)
        assert store.verify().ok and certivyn.list_runs(store).total == 1
exe = shutil.which("certivyn") or str(Path(sys.executable).parent / "certivyn")
out = subprocess.run([exe, "policies"], capture_output=True, text=True, check=True).stdout
assert "eligibility-agent" in out, out
print(f"certivyn {certivyn.__version__} works from the installed wheel: {names}; t2d template -> {d.outcome}")
