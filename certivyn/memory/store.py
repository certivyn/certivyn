"""The memory: one local SQLite file with two parts.

- The facts. They can be forgotten: the text is overwritten in the file, not only unlisted.
- The log. It only grows, each entry chained to the one before it like the run history. It holds IDs, times, people and
  reasons, never a fact's key, value or quote, so a forgotten fact does not live on in the log.

Every use happens in one transaction with its log entry: what cannot be logged does not happen, reads included.
"""

from __future__ import annotations

import hashlib
import json
import secrets
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator, Optional, Union

import yaml
from pydantic import ValidationError

from certivyn.gate import gate_run
from certivyn.gate.common import sha256_json
from certivyn.schemas.decision import ReviewRecord
from certivyn.schemas.memory import (
    CheckedQuote,
    Forgotten,
    MemoryCheck,
    MemoryFact,
    MemoryLogEntry,
    MemoryPolicy,
    NewFact,
    Provenance,
    Retrieval,
)
from certivyn.schemas.policy import GatePolicy
from certivyn.storage.store import GENESIS, canonical, utc_text, walk_chain

APPLICATION_ID = 0x4356594D  # "CVYM": marks the file as a Certivyn memory
MEMORY_VERSION = 2  # 1 was never released: it had no tenants
MIN_REASON = 10
_LOG = "seq, type, at, tenant_id, subject_id, actor, body, prev_hash, entry_hash"
_FACT = "fact_id, tenant_id, subject_id, key, body, salt, expires_at, replaced_by, log_seq"
_SCHEMA = (
    """CREATE TABLE facts (
         fact_id TEXT PRIMARY KEY, tenant_id TEXT, subject_id TEXT NOT NULL, key TEXT NOT NULL, body TEXT NOT NULL,
         salt TEXT NOT NULL, expires_at TEXT NOT NULL, replaced_by TEXT, log_seq INTEGER NOT NULL)""",
    "CREATE INDEX facts_subject ON facts (subject_id)",
    """CREATE TABLE log (
         seq INTEGER PRIMARY KEY, type TEXT NOT NULL, at TEXT NOT NULL, tenant_id TEXT, subject_id TEXT, actor TEXT NOT NULL,
         body TEXT NOT NULL, prev_hash TEXT NOT NULL, entry_hash TEXT NOT NULL)""",
    "CREATE TABLE head (id INTEGER PRIMARY KEY CHECK (id = 1), seq INTEGER NOT NULL, hash TEXT NOT NULL)",
    "CREATE TRIGGER log_no_update BEFORE UPDATE ON log BEGIN SELECT RAISE(ABORT, 'the log is append-only'); END",
    "CREATE TRIGGER log_no_delete BEFORE DELETE ON log BEGIN SELECT RAISE(ABORT, 'the log is append-only'); END",
)


class MemoryStoreError(Exception):
    """The memory cannot be opened, read or safely added to."""


class MemoryRefused(ValueError):
    """The memory works, but this may not be saved, read or forgotten. Nothing was changed."""


def load_memory_policy(source: Union[str, Path, dict[str, Any], MemoryPolicy]) -> MemoryPolicy:
    """A checked memory policy, from a dict or a YAML file."""
    if isinstance(source, MemoryPolicy):
        return source
    try:
        raw = source if isinstance(source, dict) else yaml.safe_load(Path(source).read_text(encoding="utf-8"))
        return MemoryPolicy.model_validate(raw)
    except (OSError, yaml.YAMLError) as exc:
        raise ValueError(f"cannot read the memory policy: {exc}") from exc
    except ValidationError as exc:
        raise ValueError("memory policy: " + _problems(exc)) from exc


def _problems(exc: ValidationError) -> str:
    # The bad value itself is left out: an error message can end up in a log.
    return "; ".join(f"{'.'.join(map(str, e['loc'])) or 'input'}: {e['msg']}" for e in exc.errors())


def _entry(row: tuple) -> MemoryLogEntry:
    seq, kind, at, tenant, subject, actor, body, prev, stored = row
    return MemoryLogEntry(seq=seq, type=kind, at=at, tenant_id=tenant, subject_id=subject, actor=actor, prev_hash=prev, entry_hash=stored,
                          **json.loads(body))


def _fingerprint(salt: str, body: str) -> str:
    # Without the salt, someone could test guesses ("eGFR 61?") against the log after a fact is forgotten.
    return hashlib.sha256(f"{salt}:{body}".encode("utf-8")).hexdigest()


def _said(name: str, text: str, least: int = 1) -> str:
    text = text.strip() if isinstance(text, str) else ""
    if len(text) < least:
        raise MemoryRefused(f"{name} is required" + (f" and needs at least {least} characters" if least > 1 else ""))
    return text


class MemoryStore:
    """`with MemoryStore("memory.db", policy) as memory: ...`. Saving and retrieving need the policy; checking and removing
    do not. With a `tenant_id` (a team or site) it holds only that tenant's facts: the same subject ID at two sites is never
    mixed, and without one only facts saved without one are seen. `clock` is for tests."""

    def __init__(self, path: Union[str, Path], policy: Union[MemoryPolicy, dict[str, Any], str, Path, None] = None, *,
                 tenant_id: Optional[str] = None, must_exist: bool = False, clock: Optional[Callable[[], datetime]] = None):
        self.path = Path(path)
        self.tenant_id = tenant_id
        self._policy = None if policy is None else load_memory_policy(policy)
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        if must_exist and not (self.path.exists() and self.path.stat().st_size):
            raise MemoryStoreError(f"no memory at {self.path}")
        try:
            self._db = sqlite3.connect(self.path, timeout=30, isolation_level=None)
            try:
                self._open()
            except BaseException:
                self._db.close()
                raise
        except sqlite3.Error as exc:
            raise MemoryStoreError(f"cannot open {self.path} as a Certivyn memory: {exc}") from exc

    def _open(self) -> None:
        # Deleted text is overwritten with zeros. Some SQLite builds cannot do this, so check that it is on.
        self._db.execute("PRAGMA secure_delete = ON")
        if self._db.execute("PRAGMA secure_delete").fetchone()[0] != 1:
            raise MemoryStoreError("this SQLite cannot overwrite deleted text, so nothing could really be forgotten")
        self._db.execute("BEGIN IMMEDIATE")
        try:
            if not self._db.execute("SELECT count(*) FROM sqlite_master").fetchone()[0]:
                for statement in _SCHEMA:
                    self._db.execute(statement)
                self._db.execute("INSERT INTO head VALUES (1, 0, ?)", (GENESIS,))
                self._db.execute(f"PRAGMA application_id = {APPLICATION_ID}")
                self._db.execute(f"PRAGMA user_version = {MEMORY_VERSION}")
        finally:
            if self._db.in_transaction:
                self._db.execute("COMMIT")
        if self._db.execute("PRAGMA application_id").fetchone()[0] != APPLICATION_ID:
            raise MemoryStoreError(f"{self.path} is a database, but not a Certivyn memory")
        version = self._db.execute("PRAGMA user_version").fetchone()[0]
        if version != MEMORY_VERSION:
            raise MemoryStoreError(f"{self.path} has memory format {version}; this Certivyn reads {MEMORY_VERSION}")

    def close(self) -> None:
        self._db.close()

    def __enter__(self) -> "MemoryStore":
        return self

    def __exit__(self, *_: Any) -> None:
        self.close()

    @property
    def policy(self) -> MemoryPolicy:
        if self._policy is None:
            raise MemoryRefused("this needs a memory policy: how long facts are kept, and how many one read may return")
        return self._policy

    # ---- using it ------------------------------------------------------------------------------------

    def save(self, fact: Union[NewFact, dict[str, Any]], *, run: dict[str, Any], gate_policy: Union[GatePolicy, dict, str],
             sources: dict[str, str], recorded_by: str, attempt: int = 1,
             review: Union[ReviewRecord, dict[str, Any], None] = None) -> MemoryFact:
        """Remember one fact from one run. The run is gated again here, so nobody has to be believed about it: the gate
        must allow it, or `review` must be a person's approval of that very decision. Every quote must be in `sources`."""
        who = _said("recorded_by", recorded_by)
        try:
            new = NewFact.model_validate(fact) if isinstance(fact, dict) else fact
            if isinstance(review, dict):
                review = ReviewRecord.model_validate(review)
        except ValidationError as exc:
            raise MemoryRefused("not saved: " + _problems(exc)) from exc
        policy = self.policy
        if not isinstance(run, dict) or not run.get("record_id") or not isinstance(run.get("expected_facts") or {}, dict):
            raise MemoryRefused("not saved: the run cannot be read, so nobody can say what it is about")
        decision = gate_run(run, gate_policy, sources=sources, attempt=attempt)
        approved = None
        if decision.outcome != "allow":
            if review is None:
                raise MemoryRefused(f"not saved: the gate's decision on this run is {decision.outcome}, and no person approved it")
            if review.decision_id != decision.decision_id:
                raise MemoryRefused("not saved: the review is about another decision, not the one on this run")
            if review.outcome != "allow":
                raise MemoryRefused(f"not saved: the person's decision on this run was {review.outcome}")
            approved = review.review_id
        elif review is not None and review.decision_id == decision.decision_id and review.outcome != "allow":
            raise MemoryRefused(f"not saved: a person overruled the gate on this run ({review.outcome})")
        about = {str(run["record_id"]), *(str(v) for v in (run.get("expected_facts") or {}).values())}
        if new.subject_id not in about:
            raise MemoryRefused("not saved: this run is not about that subject. The subject must be the run's record_id or one "
                                "of its expected facts, such as a patient ID")
        quotes = []
        for n, q in enumerate(new.quotes, 1):
            if q.source_id not in sources:
                raise MemoryRefused(f"not saved: quote {n} names a source that was not given ({q.source_id!r})")
            start = sources[q.source_id].find(q.text)
            if start < 0:
                raise MemoryRefused(f"not saved: quote {n} is not word for word in source {q.source_id!r}")
            quotes.append(CheckedQuote(source_id=q.source_id, text=q.text, start=start,
                                       source_sha256=hashlib.sha256(sources[q.source_id].encode("utf-8")).hexdigest()))
        with self._transaction() as now:
            held = self._facts(new.subject_id)
            current = {i for i, f in held.items() if self._state(f, held, now) == "current"}
            for parent in new.derived_from:
                if parent not in current:
                    raise MemoryRefused(f"not saved: {parent} is not a current fact about this subject, so nothing can be built on it")
            same = [i for i, f in held.items() if f.key == new.key and f.replaced_by is None and f.expires_at > now]
            if new.replaces is None and same:
                raise MemoryRefused(f"not saved: there is already a fact with this key ({same[0]}). To take its place, set replaces to it")
            if new.replaces is not None and new.replaces not in same:
                raise MemoryRefused("not saved: replaces must name this subject's fact with the same key that is in use now")
            if new.replaces is not None and new.replaces in self._family(new.derived_from, held):
                raise MemoryRefused("not saved: a fact cannot replace one that it was built from")
            days = min(new.keep_days or policy.retention_days, policy.retention_days)
            # A fact never outlives the facts it was built from: it could still reveal them.
            ends = min([now + timedelta(days=days), *(held[p].expires_at for p in new.derived_from)])
            saved = MemoryFact(
                fact_id=f"fact_{secrets.token_hex(12)}", tenant_id=self.tenant_id, subject_id=new.subject_id, key=new.key, value=new.value, quotes=quotes,
                confidence=new.confidence, derived_from=new.derived_from, replaces=new.replaces, record_id=str(run["record_id"]),
                decision_id=decision.decision_id, review_id=approved, memory_policy=f"{policy.policy_id}@{policy.version}",
                saved_by=who, saved_at=now, expires_at=ends)
            salt, body = secrets.token_hex(32), canonical(saved.model_dump(mode="json", exclude={"replaced_by"}))
            seq = self._log("save", now, saved.subject_id, who, fact_ids=[saved.fact_id], decision_id=saved.decision_id,
                            review_id=approved, replaces=new.replaces, fingerprint=_fingerprint(salt, body))
            self._db.execute("INSERT INTO facts VALUES (?,?,?,?,?,?,?,NULL,?)",
                             (saved.fact_id, self.tenant_id, saved.subject_id, saved.key, body, salt, utc_text(ends), seq))
            if new.replaces is not None:
                self._db.execute("UPDATE facts SET replaced_by = ? WHERE fact_id = ?", (saved.fact_id, new.replaces))
            return saved

    def retrieve(self, subject_id: str, *, reason: str, actor: str, keys: Optional[Iterable[str]] = None,
                 limit: Optional[int] = None) -> Retrieval:
        """One subject's current facts, newest first. Always one subject: there is no way to ask for everyone's."""
        who, why = _said("actor", actor), _said("reason", reason, MIN_REASON)
        subject = _said("subject_id", subject_id)
        if limit is not None and limit < 1:
            raise MemoryRefused("limit starts at 1")
        wanted = None if keys is None else {keys} if isinstance(keys, str) else set(keys)
        most = min(limit or self.policy.max_facts_per_read, self.policy.max_facts_per_read)
        with self._transaction() as now:
            held = self._facts(subject)
            state = {i: self._state(f, held, now) for i, f in held.items()}
            asked = [f for f in held.values() if wanted is None or f.key in wanted]
            found = sorted((f for f in asked if state[f.fact_id] == "current"), key=lambda f: (f.saved_at, f.fact_id), reverse=True)
            seq = self._log("read", now, subject, who, fact_ids=[f.fact_id for f in found[:most]], reason=why)
            return Retrieval(subject_id=subject, facts=found[:most], left_out=len(found[most:]), log_seq=seq,
                             outdated=sum(state[f.fact_id] == "outdated" for f in asked),
                             expired=sum(state[f.fact_id] == "expired" for f in asked))

    def provenance(self, fact_id: str, *, reason: str, actor: str) -> Provenance:
        """One fact, and every fact it was built from. Shows replaced facts, but not expired or forgotten ones."""
        who, why = _said("actor", actor), _said("reason", reason, MIN_REASON)
        with self._transaction() as now:
            fact, held = self._one(fact_id)
            if fact.expires_at <= now:
                raise MemoryRefused(f"{fact_id} is past its end date")
            above = [held[i] for i in self._family(fact.derived_from, held)]
            seq = self._log("provenance", now, fact.subject_id, who, fact_ids=[fact_id, *(f.fact_id for f in above)], reason=why)
            return Provenance(fact=fact, built_from=above, log_seq=seq)

    def forget(self, fact_id: Optional[str] = None, *, subject_id: Optional[str] = None, reason: str, actor: str) -> Forgotten:
        """Remove one fact and everything built from it, or all of one subject's facts. The text is overwritten in this file.
        Copies elsewhere, such as backups, are out of reach."""
        who, why = _said("actor", actor), _said("reason", reason, MIN_REASON)
        if (fact_id is None) == (subject_id is None):
            raise MemoryRefused("say what to forget: a fact_id or a subject_id")
        with self._transaction() as now:
            if fact_id is not None:
                fact, held = self._one(fact_id)
                subject, gone = fact.subject_id, self._below(fact_id, held)
            else:
                subject = _said("subject_id", subject_id or "")
                held = self._facts(subject)
                gone = list(held)
                if not gone:
                    raise MemoryRefused("there are no facts about this subject")
            for i in gone:
                texts = [q.text for q in held[i].quotes] + [held[i].value] * isinstance(held[i].value, str)
                if any(len(t) >= 5 and t.lower() in why.lower() for t in texts):
                    raise MemoryRefused("nothing was forgotten: the reason repeats the fact itself, and the log keeps reasons for "
                                        "good. Say why without it")
            seq = self._log("forget", now, subject, who, fact_ids=gone, reason=why)
            self._db.executemany("DELETE FROM facts WHERE fact_id = ?", [(i,) for i in gone])
            older = [i for i in held if i not in gone and held[i].replaced_by in gone]
            return Forgotten(fact_ids=gone, older_versions_left=older, log_seq=seq)

    def purge(self, *, actor: str) -> list[str]:
        """Remove the text of every fact past its end date. Such facts are never returned, but their text stays in the file
        until this runs: check first that nothing must be kept for an audit or a legal request."""
        who = _said("actor", actor)
        with self._transaction() as now:
            gone = [r[0] for r in self._db.execute("SELECT fact_id FROM facts WHERE tenant_id IS ? AND expires_at <= ? "
                                                   "ORDER BY fact_id", (self.tenant_id, utc_text(now)))]
            if gone:
                self._log("purge", now, None, who, fact_ids=gone)
                self._db.executemany("DELETE FROM facts WHERE fact_id = ?", [(i,) for i in gone])
            return gone

    # ---- checking it ---------------------------------------------------------------------------------

    def log(self, *, subject_id: Optional[str] = None, fact_id: Optional[str] = None, actor: Optional[str] = None,
            type: Optional[str] = None) -> list[MemoryLogEntry]:
        """Who used this tenant's memory, newest first."""
        try:
            entries = [_entry(r) for r in self._db.execute(f"SELECT {_LOG} FROM log WHERE tenant_id IS ? ORDER BY seq DESC",
                                                           (self.tenant_id,))]
        except (sqlite3.Error, ValueError, TypeError) as exc:
            raise MemoryStoreError("the log cannot be read. Run memory verify.") from exc
        return [e for e in entries if (subject_id is None or e.subject_id == subject_id) and (fact_id is None or fact_id in e.fact_ids)
                and (actor is None or e.actor == actor) and (type is None or e.type == type)]

    def verify(self, expected_head: Optional[str] = None) -> MemoryCheck:
        """Check the log's chain, then every fact against the log, for all tenants. `expected_head` is a head copied earlier, as in the run history."""
        try:
            self._db.execute("BEGIN")
            try:
                head = self._db.execute("SELECT seq, hash FROM head WHERE id = 1").fetchone()
                rows = list(self._db.execute(f"SELECT {_LOG} FROM log ORDER BY seq"))
                facts = list(self._db.execute(f"SELECT {_FACT} FROM facts"))
            finally:
                if self._db.in_transaction:
                    self._db.execute("COMMIT")
        except sqlite3.Error as exc:
            return MemoryCheck(ok=False, n_facts=0, n_entries=0, problem=f"the file cannot be read as a memory: {exc}")
        chain = walk_chain(rows, head, expected_head, read=_entry)
        if not chain.ok:
            return MemoryCheck(ok=False, n_facts=len(facts), n_entries=chain.n_entries, problem=f"the log: {chain.problem}")
        entries = [_entry(r) for r in rows]
        there: dict[str, MemoryLogEntry] = {}
        replaced: dict[str, str] = {}
        for e in entries:
            if e.type == "save":
                there[e.fact_ids[0]] = e
                if e.replaces:
                    replaced[e.replaces] = e.fact_ids[0]
            elif e.type in ("forget", "purge"):
                for i in e.fact_ids:
                    there.pop(i, None)

        def bad(problem: str) -> MemoryCheck:
            return MemoryCheck(ok=False, n_facts=len(facts), n_entries=len(entries), problem=problem)

        for row in facts:
            if row[0] not in there:
                return bad(f"{row[0]} is in the memory, but the log does not say it was saved, or says it was removed")
            problem = self._changed(row, there[row[0]])
            if problem or row[7] != replaced.get(row[0]):
                return bad(problem or f"{row[0]} was changed: the log disagrees about what replaced it")
        missing = sorted(set(there) - {row[0] for row in facts})
        if missing:
            return bad(f"{missing[0]} is missing: the log does not say it was forgotten")
        return MemoryCheck(ok=True, n_facts=len(facts), n_entries=len(entries), head=chain.head)

    # ---- inside --------------------------------------------------------------------------------------

    @contextmanager
    def _transaction(self) -> Iterator[datetime]:
        """All of it, with its log entry, or none of it."""
        try:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                now = self._clock()
                if now.tzinfo is None:
                    raise MemoryStoreError("the clock needs a time zone")
                yield now.astimezone(timezone.utc)
                self._db.execute("COMMIT")
            except BaseException:
                if self._db.in_transaction:
                    self._db.execute("ROLLBACK")
                raise
        except sqlite3.Error as exc:
            raise MemoryStoreError(f"nothing was done: {exc}") from exc

    def _log(self, kind: str, now: datetime, subject: Optional[str], actor: str, **body: Any) -> int:
        seq, prev = self._db.execute("SELECT seq, hash FROM head WHERE id = 1").fetchone() or (None, None)
        last = self._db.execute(f"SELECT {_LOG} FROM log ORDER BY seq DESC LIMIT 1").fetchone()
        if not ((seq, prev) == (0, GENESIS) if last is None else (last[0], last[-1]) == (seq, prev) and sha256_json(list(last[:-1])) == prev):
            raise MemoryStoreError("the end of the log has been changed, so nothing was done. Run memory verify to see where.")
        row = (seq + 1, kind, utc_text(now), self.tenant_id, subject, actor, canonical({k: v for k, v in body.items() if v is not None}), prev)
        stored = sha256_json(list(row))
        self._db.execute("INSERT INTO log VALUES (?,?,?,?,?,?,?,?,?)", (*row, stored))
        self._db.execute("UPDATE head SET seq = ?, hash = ? WHERE id = 1", (seq + 1, stored))
        return seq + 1

    @staticmethod
    def _changed(row: tuple, entry: Optional[MemoryLogEntry]) -> Optional[str]:
        fact_id, tenant, subject, key, body, salt, expires, _, seq = row
        try:
            fact = MemoryFact.model_validate_json(body)
            same = entry is not None and entry.type == "save" and entry.seq == seq and entry.fact_ids == [fact_id] \
                and entry.fingerprint == _fingerprint(salt, body) \
                and (fact.fact_id, fact.tenant_id, fact.subject_id, fact.key, utc_text(fact.expires_at)) \
                == (fact_id, tenant, subject, key, expires) and (entry.tenant_id, entry.subject_id) == (tenant, subject)
        except (ValueError, TypeError):
            same = False
        return None if same else f"{fact_id} was changed: it no longer matches the log"

    def _facts(self, subject_id: str) -> dict[str, MemoryFact]:
        """One subject's facts, each checked against its log entry first: a changed fact is never used."""
        out = {}
        for row in self._db.execute(f"SELECT {_FACT} FROM facts WHERE tenant_id IS ? AND subject_id = ? ORDER BY log_seq",
                                    (self.tenant_id, subject_id)).fetchall():
            saved = self._db.execute(f"SELECT {_LOG} FROM log WHERE seq = ?", (row[8],)).fetchone()
            try:
                entry = _entry(saved) if saved and sha256_json(list(saved[:-1])) == saved[-1] else None
            except (ValueError, TypeError):
                entry = None
            problem = self._changed(row, entry)
            if problem:
                raise MemoryStoreError(f"{problem}. Nothing was done. Run memory verify.")
            out[row[0]] = MemoryFact.model_validate({**json.loads(row[4]), "replaced_by": row[7]})
        return out

    def _one(self, fact_id: str) -> tuple[MemoryFact, dict[str, MemoryFact]]:
        row = self._db.execute("SELECT subject_id FROM facts WHERE fact_id = ? AND tenant_id IS ?", (fact_id, self.tenant_id)).fetchone()
        if row is None:
            raise MemoryRefused(f"there is no fact {fact_id!r} here: it was never saved, or it was removed (see the log)")
        held = self._facts(row[0])
        return held[fact_id], held

    @staticmethod
    def _family(start: Iterable[str], held: dict[str, MemoryFact]) -> list[str]:
        """These facts and every fact they were built from, nearest first."""
        seen: list[str] = []
        todo = list(start)
        while todo:
            i = todo.pop(0)
            if i in held and i not in seen:
                seen.append(i)
                todo += held[i].derived_from
        return seen

    @staticmethod
    def _below(fact_id: str, held: dict[str, MemoryFact]) -> list[str]:
        """This fact and every fact built from it, directly or not."""
        gone = [fact_id]
        for i in gone:
            gone += [j for j, f in held.items() if i in f.derived_from and j not in gone]
        return gone

    def _state(self, fact: MemoryFact, held: dict[str, MemoryFact], now: datetime) -> str:
        if fact.expires_at <= now:
            return "expired"
        family = [fact, *(held[i] for i in self._family(fact.derived_from, held))]
        return "outdated" if any(f.replaced_by is not None for f in family) else "current"
