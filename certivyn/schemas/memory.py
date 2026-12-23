"""What an agent may remember: a fact, the exact words it came from, how long it is kept, and the log of its use."""

from __future__ import annotations

from datetime import datetime
from typing import Literal, Optional, Union

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictFloat, StrictInt, StrictStr, field_validator

MEMORY_SCHEMA_VERSION = "0.1"

Value = Union[StrictBool, StrictInt, StrictFloat, StrictStr]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)


class MemoryPolicy(_Strict):
    """How long facts are kept and how many one read may return. There is no default for how long: you decide."""

    policy_id: str = Field(pattern=r"^[a-z0-9][a-z0-9._-]{0,63}$")
    version: int = Field(ge=1)
    description: Optional[str] = None
    retention_days: int = Field(ge=1, le=36500, description="A fact is never returned after this many days.")
    max_facts_per_read: int = Field(default=20, ge=1, le=1000)


class Quote(_Strict):
    """The exact words a fact came from."""

    source_id: str = Field(min_length=1, max_length=200)
    text: str = Field(max_length=2000)

    @field_validator("text")
    @classmethod
    def _long_enough(cls, text: str) -> str:
        if len(text.strip()) < 5:
            raise ValueError("a quote needs at least 5 characters: a shorter one matches almost any text")
        return text


class NewFact(_Strict):
    """A fact to remember."""

    subject_id: str = Field(min_length=1, max_length=200, description="Who or what it is about. Use a code, never a name.")
    key: str = Field(pattern=r"^[a-z0-9][a-z0-9_.-]{0,63}$", description="What it is, e.g. egfr. One active fact for each key.")
    value: Value
    quotes: list[Quote] = Field(min_length=1, max_length=20)
    confidence: Optional[float] = Field(default=None, ge=0.0, le=1.0, description="The agent's own, if it gives one.")
    derived_from: list[str] = Field(default_factory=list, max_length=100, description="Facts this one was built from.")
    replaces: Optional[str] = Field(default=None, description="The fact this one takes the place of.")
    keep_days: Optional[int] = Field(default=None, ge=1, description="To keep it for less time than the policy allows.")

    @field_validator("value")
    @classmethod
    def _value_fits(cls, value: Value) -> Value:
        if isinstance(value, str) and not 0 < len(value.strip()) <= 500:
            raise ValueError("a text value needs 1 to 500 characters")
        return value


class CheckedQuote(Quote):
    """A quote that was found, word for word, in the source."""

    start: int = Field(ge=0)
    source_sha256: str


class MemoryFact(_Strict):
    fact_id: str
    tenant_id: Optional[str] = None
    subject_id: str
    key: str
    value: Value
    quotes: list[CheckedQuote] = Field(min_length=1)
    confidence: Optional[float] = None
    derived_from: list[str] = Field(default_factory=list)
    replaces: Optional[str] = None
    replaced_by: Optional[str] = None
    record_id: str = Field(description="The run it came from.")
    decision_id: str = Field(description="The gate decision on that run.")
    review_id: Optional[str] = Field(default=None, description="The person's approval, if the gate did not allow the run itself.")
    memory_policy: str = Field(description="The memory policy it was saved under, as id@version.")
    saved_by: str
    saved_at: datetime
    expires_at: datetime
    schema_version: str = MEMORY_SCHEMA_VERSION


class Retrieval(_Strict):
    """What one read returned. The numbers say what was held back, never what it was."""

    subject_id: str
    facts: list[MemoryFact]
    left_out: int = Field(default=0, description="Current facts beyond the limit: ask for specific keys.")
    outdated: int = Field(default=0, description="Facts not returned because they, or a fact they were built from, were replaced.")
    expired: int = Field(default=0, description="Facts past their end date whose text is still in the file: run purge.")
    log_seq: int = Field(description="This read's entry in the log.")


class Forgotten(_Strict):
    fact_ids: list[str] = Field(description="Every fact removed, including those built from it.")
    older_versions_left: list[str] = Field(
        default_factory=list, description="Facts that the removed ones had replaced. Their text is still in the file.")
    log_seq: int


class Provenance(_Strict):
    """A fact and every fact it was built from, nearest first."""

    fact: MemoryFact
    built_from: list[MemoryFact]
    log_seq: int


class MemoryLogEntry(_Strict):
    """One use of the memory. It never holds a fact's key, value or quote."""

    seq: int
    type: Literal["save", "read", "provenance", "forget", "purge"]
    at: datetime
    tenant_id: Optional[str] = None
    subject_id: Optional[str]
    actor: str
    fact_ids: list[str]
    reason: Optional[str] = None
    decision_id: Optional[str] = None
    review_id: Optional[str] = None
    replaces: Optional[str] = None
    fingerprint: Optional[str] = Field(default=None, description="Of a saved fact, mixed with a secret that is removed with the fact.")
    prev_hash: str
    entry_hash: str


class MemoryAudit(_Strict):
    """Who used the memory, newest first, and whether the whole memory is intact."""

    total: int
    entries: list[MemoryLogEntry]
    intact: bool
    problem: Optional[str] = None


class MemoryCheck(_Strict):
    ok: bool
    n_facts: int
    n_entries: int
    head: Optional[str] = None
    problem: Optional[str] = None
