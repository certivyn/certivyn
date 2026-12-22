"""Export the history as one JSON file that its reader can check without the store."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional, Union

from certivyn.schemas.history import HistoryCheck
from certivyn.storage.store import COLUMNS, ResultStore, StoreError, canonical, walk_chain

FORMAT = "certivyn-history-export-1"


def _readable(body: str) -> Any:
    """The record as an object, if that gives back the exact stored text; otherwise the text itself."""
    try:
        obj = json.loads(body)
        return obj if isinstance(obj, dict) and canonical(obj) == body else body
    except (ValueError, TypeError):
        return body


def export_history(store: ResultStore, path: Union[str, Path], *, project_id: Optional[str] = None,
                   tenant_id: Optional[str] = None) -> HistoryCheck:
    """Write the history to a new JSON file (an existing file is never replaced). A history that fails its check is
    still exported, with the problem stated, because an auditor needs to see it. Returns the check."""
    rows, head, check = store.snapshot(project_id=project_id, tenant_id=tenant_id)
    entries = [{**dict(zip((*COLUMNS, "entry_hash"), r)), "body": _readable(r[COLUMNS.index("body")])} for r in rows]
    data = {"format": FORMAT, "exported_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "complete": project_id is None and tenant_id is None,
            "project_id": project_id, "tenant_id": tenant_id, "head": head,
            "check": check.model_dump(mode="json"), "entries": entries}
    try:
        with Path(path).open("x", encoding="utf-8", newline="\n") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=1)
            fh.write("\n")
    except FileExistsError as exc:
        raise StoreError(f"{path} already exists: choose a new name") from exc
    return check


def verify_export(path: Union[str, Path], expected_head: Optional[str] = None) -> HistoryCheck:
    """Check an exported file. A complete export is checked like the history itself. An export of one project or
    tenant has gaps by design, so each entry is checked against its own fingerprint, and `problem` says so."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        if data["format"] != FORMAT:
            raise ValueError("unknown format")
        rows = []
        for e in data["entries"]:
            body = e["body"] if isinstance(e["body"], str) else canonical(e["body"])
            rows.append(tuple(body if c == "body" else e[c] for c in (*COLUMNS, "entry_hash")))
        seq, _, digest = (data["head"] or "").partition(":")
        head = (int(seq), digest) if seq else None
        complete = data["complete"]
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise StoreError(f"{path} is not a Certivyn history export") from exc
    return walk_chain(rows, head, expected_head, complete=complete is True)
