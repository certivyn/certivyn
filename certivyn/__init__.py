"""Certivyn: decides, with a recorded reason, whether a clinical AI agent's output may be finalized,
sent back for refinement, or must go to a person. Built on Concordyn's measurements.

Synthetic data only in this repository. Not for clinical use.
"""

__version__ = "0.4.0.dev0"

from certivyn.gate import gate_benchmark, gate_release, gate_run, gate_runs  # noqa: E402
from certivyn.orchestration.critic import critique_run  # noqa: E402
from certivyn.policies import PolicyError, load_policy, policy_sha256, validate_policy  # noqa: E402
from certivyn.reporting import explain_decision  # noqa: E402
from certivyn.review import record_review  # noqa: E402
from certivyn.schemas import GateDecision, GatePolicy, GateReason, ReviewRecord  # noqa: E402
from certivyn.storage import (  # noqa: E402
    ResultStore,
    StoreError,
    compare_runs,
    export_history,
    get_metric_trend,
    list_alerts,
    list_runs,
    verify_export,
)

__all__ = [
    "__version__", "GateDecision", "GatePolicy", "GateReason", "PolicyError", "ResultStore", "ReviewRecord",
    "StoreError", "compare_runs", "critique_run", "explain_decision", "export_history", "gate_benchmark", "gate_release",
    "gate_run", "gate_runs", "get_metric_trend", "list_alerts", "list_runs", "load_policy", "policy_sha256",
    "record_review", "validate_policy", "verify_export",
]
