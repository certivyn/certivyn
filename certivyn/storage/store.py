"""The result store: one local SQLite file, append-only, each record chained to the one before it.

What the chain shows, and what it cannot:
- Changing, deleting, inserting or reordering a record breaks the chain, and `verify` names where. The store
  also keeps the chain's latest fingerprint (the head), so deleting the newest record shows too.
- It shows tampering; it does not prevent it. The fingerprints use no secret key, so someone with write access
  to the file who rewrites every later record and the head leaves a chain that checks out. To catch that, copy
  the head somewhere they cannot change and pass it to `verify(expected_head=...)`.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Iterator, Optional, Union

from pydantic import ValidationError

from certivyn.gate.common import sha256_json
from certivyn.schemas.decision import GateDecision, ReviewRecord
from certivyn.schemas.history import HistoryCheck, HistoryEntry
from certivyn.storage.measurements import measurements_from_report

APPLICATION_ID = 0x43565659  # "CVVY": marks the file as a Certivyn store
STORE_VERSION = 1
GENESIS = "0" * 64
_COLUMNS = ("seq", "type", "recorded_at", "project_id", "tenant_id", "recorded_by", "origin", "body", "prev_hash")
_SCHEMA = (
    """CREATE TABLE entries (
         seq INTEGER PRIMARY KEY, type TEXT NOT NULL, recorded_at TEXT NOT NULL, project_id TEXT, tenant_id TEXT,
         recorded_by TEXT, origin TEXT NOT NULL, body TEXT NOT NULL, prev_hash TEXT NOT NULL,
         entry_hash TEXT NOT NULL)""",
    "CREATE TABLE head (id INTEGER PRIMARY KEY CHECK (id = 1), seq INTEGER NOT NULL, hash TEXT NOT NULL)",
    # Guards against accidents and careless edits. The chain is what shows a deliberate one.
    "CREATE TRIGGER entries_no_update BEFORE UPDATE ON entries "
    "BEGIN SELECT RAISE(ABORT, 'history is append-only'); END",
    "CREATE TRIGGER entries_no_delete BEFORE DELETE ON entries "
    "BEGIN SELECT RAISE(ABORT, 'history is append-only'); END",
)


class StoreError(Exception):
    """The store cannot be opened, read or safely added to."""


def utc_text(when: Union[datetime, str, None]) -> str:
    """One fixed form, so times sort as text. A time without a zone is refused, except a plain date (midnight UTC)."""
    if when is None:
        when = datetime.now(timezone.utc)
    if isinstance(when, str):
        text = when.strip()
        try:
            when = datetime.fromisoformat(text)
        except ValueError as exc:
            raise ValueError(f"not a date or time: {text!r}") from exc
        if len(text) == 10:
            when = when.replace(tzinfo=timezone.utc)
    if when.tzinfo is None:
        raise ValueError(f"{when.isoformat()} needs a time zone")
    return when.astimezone(timezone.utc).isoformat(timespec="microseconds")


def _canonical(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _decision_body(decision: GateDecision, report: Any) -> str:
    measurements = []
    if report is not None:
        if decision.kind != "release":
            raise ValueError("a report belongs to a release decision, not a run decision")
        if hasattr(report, "model_dump"):
            report = report.model_dump(mode="json")
        prov = report.get("provenance", {}) if isinstance(report, dict) else {}
        # A report without a fingerprint was judged by its own hash, so check it the same way.
        found = prov.get("input_sha256") if isinstance(prov, dict) and prov.get("input_sha256") else sha256_json(report)
        settings = prov.get("config_sha256") if isinstance(prov, dict) else None
        if found != decision.input_sha256 or (decision.settings_sha256 and settings != decision.settings_sha256):
            raise ValueError("this report is not the one the decision was made on (fingerprints differ)")
        measurements = [m.model_dump(mode="json") for m in measurements_from_report(report)]
    return _canonical({"decision": decision.model_dump(mode="json"), "measurements": measurements})


def _review_body(review: ReviewRecord) -> str:
    return _canonical({"review": review.model_dump(mode="json")})


class ResultStore:
    """`with ResultStore("history.db") as store: ...`. Creates the file unless `read_only`."""

    def __init__(self, path: Union[str, Path], *, read_only: bool = False):
        self.path = Path(path)
        self.read_only = read_only
        exists = self.path.exists() and self.path.stat().st_size > 0
        if read_only and not exists:
            raise StoreError(f"no history at {self.path}")
        try:
            if read_only:
                self._db = sqlite3.connect(self.path.resolve().as_uri() + "?mode=ro", uri=True, timeout=30,
                                           isolation_level=None)
            else:
                self._db = sqlite3.connect(self.path, timeout=30, isolation_level=None)
            try:
                self._open()
            except BaseException:
                self._db.close()
                raise
        except sqlite3.Error as exc:
            raise StoreError(f"cannot open {self.path} as a Certivyn history: {exc}") from exc

    def _open(self) -> None:
        if not self.read_only:
            self._db.execute("BEGIN IMMEDIATE")
        try:
            tables = self._db.execute("SELECT count(*) FROM sqlite_master").fetchone()[0]
            if not tables and not self.read_only:
                for statement in _SCHEMA:
                    self._db.execute(statement)
                self._db.execute("INSERT INTO head VALUES (1, 0, ?)", (GENESIS,))
                self._db.execute(f"PRAGMA application_id = {APPLICATION_ID}")
                self._db.execute(f"PRAGMA user_version = {STORE_VERSION}")
        finally:
            if self._db.in_transaction:
                self._db.execute("COMMIT")
        if self._db.execute("PRAGMA application_id").fetchone()[0] != APPLICATION_ID:
            raise StoreError(f"{self.path} is a database, but not a Certivyn history")
        version = self._db.execute("PRAGMA user_version").fetchone()[0]
        if version != STORE_VERSION:
            raise StoreError(f"{self.path} has history format {version}; this Certivyn reads {STORE_VERSION}")

    def close(self) -> None:
        self._db.close()

    def __enter__(self) -> "ResultStore":
        return self

    def __exit__(self, *_: Any) -> None:
        self.close()

    # ---- writing -------------------------------------------------------------------------------------

    def record_decision(self, decision: Union[GateDecision, dict[str, Any]], report: Any = None, *,
                        project_id: Optional[str] = None, tenant_id: Optional[str] = None,
                        recorded_by: Optional[str] = None, recorded_at: Optional[datetime] = None) -> HistoryEntry:
        """Save a decision. For a release decision give the `report` it was made on, so its summary numbers are
        kept for comparisons and trends; the report itself, and any patient record in it, is not stored."""
        d = GateDecision.model_validate(decision) if isinstance(decision, dict) else decision
        row = ("decision", utc_text(recorded_at), project_id, tenant_id, recorded_by, "recorded",
               _decision_body(d, report))
        return self._append([row])[0]

    def record_decisions(self, decisions: Iterable[GateDecision], *, project_id: Optional[str] = None,
                         tenant_id: Optional[str] = None, recorded_by: Optional[str] = None,
                         recorded_at: Optional[datetime] = None) -> list[HistoryEntry]:
        """Save many decisions together: all of them, or none if anything fails."""
        at = utc_text(recorded_at)
        return self._append([("decision", at, project_id, tenant_id, recorded_by, "recorded", _decision_body(d, None))
                             for d in decisions])

    def record_review(self, review: Union[ReviewRecord, dict[str, Any]], *, project_id: Optional[str] = None,
                      tenant_id: Optional[str] = None, recorded_by: Optional[str] = None) -> HistoryEntry:
        """Save a person's review. The decision it is about must already be in the history; the review is filed
        under that decision's project and tenant unless others are given."""
        rv = ReviewRecord.model_validate(review) if isinstance(review, dict) else review
        about = [e for e in self.entries() if e.decision and e.decision.decision_id == rv.decision_id]
        if not about:
            raise StoreError(f"decision {rv.decision_id[:12]} is not in this history: record the decision first")
        return self._append([("review", utc_text(None), project_id or about[-1].project_id,
                              tenant_id or about[-1].tenant_id, recorded_by, "recorded", _review_body(rv))])[0]

    def import_log(self, path: Union[str, Path], *, project_id: Optional[str] = None,
                   tenant_id: Optional[str] = None) -> tuple[int, int]:
        """Import a log written by `--log` (Certivyn 0.1 or later): every line, or nothing if any line is bad.
        Lines imported before are skipped, so running it twice is safe. Returns (added, skipped).
        Entries keep the time in the log and are marked 'imported': the chain vouches for them only from now on."""
        rows, problems = [], []
        for n, line in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), 1):
            if not line.strip():
                continue
            try:
                e = json.loads(line)
                kind = e["type"]
                if kind == "decision":
                    body = _decision_body(GateDecision.model_validate(e["record"]), None)
                elif kind == "review":
                    body = _review_body(ReviewRecord.model_validate(e["record"]))
                else:
                    raise ValueError(f"unknown type {kind!r}")
                rows.append((kind, utc_text(e["logged_at"]), project_id, tenant_id, None, "imported", body))
            except (ValueError, KeyError, TypeError, AttributeError) as exc:
                what = f"{exc.error_count()} field problem(s)" if isinstance(exc, ValidationError) else \
                    f"missing {exc}" if isinstance(exc, KeyError) else str(exc)
                problems.append(f"line {n}: {what}")
        if problems:
            raise StoreError(f"{path}: nothing was imported. " + "; ".join(problems[:20])
                             + (f"; and {len(problems) - 20} more" if len(problems) > 20 else ""))
        # A log can hold the same decision twice at the same time, so count copies instead of using a set.
        have: dict[tuple, int] = {}
        for row in self._db.execute("SELECT type, recorded_at, project_id, tenant_id, recorded_by, origin, body "
                                    "FROM entries WHERE origin = 'imported'"):
            have[tuple(row)] = have.get(tuple(row), 0) + 1
        new = []
        for row in rows:
            if have.get(row, 0):
                have[row] -= 1
            else:
                new.append(row)
        self._append(new)
        return len(new), len(rows) - len(new)

    def _append(self, rows: list[tuple]) -> list[HistoryEntry]:
        if self.read_only:
            raise StoreError("this history was opened read-only")
        out = []
        try:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                seq, prev = self._db.execute("SELECT seq, hash FROM head WHERE id = 1").fetchone() or (None, None)
                last = self._db.execute(f"SELECT {', '.join(_COLUMNS)}, entry_hash FROM entries "
                                        "ORDER BY seq DESC LIMIT 1").fetchone()
                sound = (seq, prev) == (0, GENESIS) if last is None else \
                    (last[0], last[-1]) == (seq, prev) and sha256_json(list(last[:-1])) == prev
                if not sound:
                    raise StoreError("the end of this history has been changed, so nothing was added. "
                                     "Run verify-history to see where.")
                for row in rows:
                    seq += 1
                    full = (seq, *row, prev)
                    prev = sha256_json(list(full))
                    self._db.execute("INSERT INTO entries VALUES (?,?,?,?,?,?,?,?,?,?)", (*full, prev))
                    out.append(self._entry((*full, prev)))
                if rows:
                    self._db.execute("UPDATE head SET seq = ?, hash = ? WHERE id = 1", (seq, prev))
                self._db.execute("COMMIT")
            except BaseException:
                if self._db.in_transaction:
                    self._db.execute("ROLLBACK")
                raise
        except sqlite3.Error as exc:
            raise StoreError(f"nothing was recorded: {exc}") from exc
        return out

    # ---- reading -------------------------------------------------------------------------------------

    @staticmethod
    def _entry(row: tuple) -> HistoryEntry:
        data = dict(zip((*_COLUMNS, "entry_hash"), row))
        body = json.loads(data.pop("body"))
        return HistoryEntry.model_validate({**data, **body})

    def entries(self, *, project_id: Optional[str] = None, tenant_id: Optional[str] = None) -> Iterator[HistoryEntry]:
        """Every entry in chain order, optionally for one project or tenant."""
        where, args = [], []
        for name, value in (("project_id", project_id), ("tenant_id", tenant_id)):
            if value is not None:
                where.append(f"{name} = ?")
                args.append(value)
        sql = f"SELECT {', '.join(_COLUMNS)}, entry_hash FROM entries" \
            + (f" WHERE {' AND '.join(where)}" if where else "") + " ORDER BY seq"
        try:
            for row in self._db.execute(sql, args):
                try:
                    yield self._entry(row)
                except ValueError as exc:
                    raise StoreError(f"entry {row[0]} cannot be read. Run verify-history.") from exc
        except sqlite3.Error as exc:
            raise StoreError(f"cannot read {self.path}: {exc}") from exc

    def head(self) -> Optional[str]:
        """The latest fingerprint as 'seq:hash', or None if empty. Keep a copy elsewhere to anchor the history."""
        row = self._db.execute("SELECT seq, hash FROM head WHERE id = 1").fetchone()
        return f"{row[0]}:{row[1]}" if row and row[0] else None

    def verify(self, expected_head: Optional[str] = None) -> HistoryCheck:
        """Walk the whole chain and name the first problem. `expected_head` is a head copied earlier: the
        history must still contain it, which also catches a chain rewritten from end to end."""
        want_seq = want_hash = None
        if expected_head is not None:
            left, _, want_hash = expected_head.strip().partition(":")
            if not left.isdigit() or int(left) < 1 or len(want_hash) != 64:
                raise ValueError("expected_head looks like '523:' followed by 64 characters")
            want_seq = int(left)
        n, prev = 0, GENESIS

        def bad(seq: Optional[int], problem: str) -> HistoryCheck:
            return HistoryCheck(ok=False, n_entries=n, first_bad_seq=seq, problem=problem)

        try:
            self._db.execute("BEGIN")  # one consistent view while another process may be adding
            try:
                for row in self._db.execute(f"SELECT {', '.join(_COLUMNS)}, entry_hash FROM entries ORDER BY seq"):
                    seq, before, stored = row[0], row[-2], row[-1]
                    if seq != n + 1:
                        return bad(n + 1, f"entry {n + 1} is missing" if seq > n + 1 else f"unexpected entry {seq}")
                    if sha256_json(list(row[:-1])) != stored:
                        return bad(seq, f"entry {seq} was changed: it no longer matches its fingerprint")
                    if before != prev:
                        return bad(seq, f"entry {seq} does not follow from the entry before it")
                    try:
                        self._entry(row)
                    except ValueError:
                        return bad(seq, f"entry {seq} is not a valid record")
                    if seq == want_seq and stored != want_hash:
                        return bad(seq, f"entry {seq} is not the one your saved head names: the history was rewritten")
                    n, prev = seq, stored
                head = self._db.execute("SELECT seq, hash FROM head WHERE id = 1").fetchone()
                if head is None:
                    return bad(None, "the record of the chain's end is missing")
                if head[0] > n:
                    return bad(n + 1, f"entry {n + 1} is missing: the history should end at entry {head[0]}")
                if tuple(head) != (n, prev):
                    return bad(n or None, "the record of the chain's end does not match the last entry")
                if want_seq is not None and want_seq > n:
                    return bad(n + 1, f"entry {n + 1} is missing: your saved head is entry {want_seq}")
            finally:
                if self._db.in_transaction:
                    self._db.execute("COMMIT")
        except sqlite3.Error as exc:
            return bad(None, f"the file cannot be read as a history: {exc}")
        return HistoryCheck(ok=True, n_entries=n, head=f"{n}:{prev}" if n else None)
