"""Optional run history: a result store whose records are chained, and tools that read it."""

from certivyn.storage.history import compare_runs, get_metric_trend, list_runs
from certivyn.storage.measurements import measurements_from_report
from certivyn.storage.store import ResultStore, StoreError

__all__ = ["ResultStore", "StoreError", "compare_runs", "get_metric_trend", "list_runs",
           "measurements_from_report"]
