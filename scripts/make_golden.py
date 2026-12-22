"""Write the golden decision files that tests/test_determinism.py compares byte for byte.

Run only after a deliberate change to decisions:  python scripts/make_golden.py
Both version numbers are normalised, so a new release alone does not change these files. They were last
written by the released Certivyn 0.1.0: while they stay unchanged, later versions decide exactly as 0.1.0 did.
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from concordyn.packs import FilesystemLoader  # noqa: E402

from certivyn import gate_release, gate_runs  # noqa: E402
from tests.conftest import AGENT, RECORDED_PACK, SCREENER, TRAJECTORY_PACK, example, live_runs  # noqa: E402

GOLDEN = ROOT / "tests" / "golden"


def decision_line(decision) -> str:
    data = decision.model_dump(mode="json")
    data["concordyn_version"] = data["certivyn_version"] = "(normalised)"
    return json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def build() -> dict[str, list[str]]:
    loader = FilesystemLoader()
    out: dict[str, list[str]] = {}
    for pack_id, run_id in ((TRAJECTORY_PACK, "clean"), (TRAJECTORY_PACK, "planted_faults"),
                            (RECORDED_PACK, "claude-haiku-4-5")):
        pack = loader.load(pack_id)
        decisions = gate_runs(live_runs(pack.records(run_id)), example(AGENT), sources=pack.sources())
        out[f"run_gate.{pack_id}.{run_id}"] = [decision_line(d) for d in decisions]
    lines = []
    for meta in loader.list_packs():
        pack = loader.load(meta.pack_id)
        for run_id in meta.runs:
            policy = example(AGENT if meta.pack_id in (TRAJECTORY_PACK, RECORDED_PACK) else SCREENER)
            d = gate_release(pack.evaluate(run_id), policy, subject_id=f"{meta.pack_id}/{run_id}")
            lines.append(decision_line(d))
    out["release_gate.all_reference_runs"] = lines
    return out


def digest(lines: list[str]) -> str:
    return hashlib.sha256(("\n".join(lines) + "\n").encode("utf-8")).hexdigest()


def main() -> None:
    GOLDEN.mkdir(parents=True, exist_ok=True)
    built = build()
    digests = {name: {"decisions": len(lines), "sha256": digest(lines)} for name, lines in sorted(built.items())}
    (GOLDEN / "digests.json").write_text(json.dumps(digests, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    # The release decisions in full, so a reader can see exactly what the gate decided.
    (GOLDEN / "release_gate.all_reference_runs.jsonl").write_text(
        "\n".join(built["release_gate.all_reference_runs"]) + "\n", encoding="utf-8")
    print(json.dumps(digests, indent=2))


if __name__ == "__main__":
    main()
