"""API keys for the MCP server: who may read the history, save to it, record a review, or use the memory.

A key is 256 random bits, shown once. The key file holds only its SHA-256 fingerprint, which cannot be turned
back into the key. `Authenticator` is the plug-in point: anything with an `authenticate(token)` method, such as a
single sign-on check, can replace the key file.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, Literal, Optional, Protocol, Union

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

Permission = Literal["read", "save", "review", "memory-read", "memory-save", "memory-forget"]
PREFIX = "cvn_"


class AccessError(Exception):
    """The key file cannot be used, or a key may not do this."""


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Principal(_Strict):
    """Who is calling, and what they may do."""

    key_id: str
    actor: str = Field(min_length=1)
    permissions: frozenset[Permission]
    tenant_id: Optional[str] = None

    @model_validator(mode="after")
    def _duties_stay_apart(self) -> "Principal":
        if {"save", "review"} <= self.permissions:
            raise ValueError("one key cannot both save and review: an agent must not approve its own output")
        if {"memory-save", "review"} <= self.permissions:
            raise ValueError("one key cannot both review and save facts: an agent must not approve its own output")
        if "memory-forget" in self.permissions and self.permissions & {"save", "memory-save"}:
            raise ValueError("one key cannot both save and forget: an agent must not erase its own tracks")
        return self

    @property
    def label(self) -> str:
        return f"{self.actor} (key {self.key_id})"


class Authenticator(Protocol):
    def authenticate(self, token: str) -> Optional[Principal]:
        """The caller this token belongs to, or None if it is not valid."""


class KeyRecord(Principal):
    key_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    created_at: str
    revoked_at: Optional[str] = None


class _KeyList(_Strict):
    format: Literal["certivyn-keys-1"] = "certivyn-keys-1"
    keys: list[KeyRecord] = Field(default_factory=list)


def _fingerprint(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class KeyFile:
    """A JSON file of key fingerprints. It is read again on every call, so a revoked key stops at once."""

    def __init__(self, path: Union[str, Path]):
        self.path = Path(path)

    def records(self) -> list[KeyRecord]:
        try:
            return _KeyList.model_validate_json(self.path.read_text(encoding="utf-8")).keys
        except FileNotFoundError as exc:
            raise AccessError(f"no key file at {self.path}") from exc
        except (OSError, ValidationError, UnicodeDecodeError) as exc:
            # The problem is not quoted: someone may have pasted a real key into the file.
            raise AccessError(f"{self.path} is not a valid key file") from exc

    def authenticate(self, token: str) -> Optional[Principal]:
        given, found = _fingerprint(token), None
        for k in self.records():
            if hmac.compare_digest(k.key_sha256, given) and k.revoked_at is None:
                found = Principal(key_id=k.key_id, actor=k.actor, permissions=k.permissions, tenant_id=k.tenant_id)
        return found

    def add(self, actor: str, permissions: Iterable[Permission] = ("read",), *,
            tenant_id: Optional[str] = None) -> tuple[str, KeyRecord]:
        """Make a key. Returns (key, record): the key is not kept anywhere, so save it now."""
        records = self.records() if self.path.exists() else []
        token = PREFIX + secrets.token_urlsafe(32)
        try:
            record = KeyRecord(key_id=secrets.token_hex(4), actor=actor.strip(), permissions=frozenset(permissions),
                               tenant_id=tenant_id, key_sha256=_fingerprint(token),
                               created_at=datetime.now(timezone.utc).isoformat(timespec="seconds"))
        except ValidationError as exc:
            raise AccessError("; ".join(e["msg"] for e in exc.errors())) from exc
        self._write([*records, record])
        return token, record

    def revoke(self, key_id: str) -> KeyRecord:
        records = self.records()
        hit = next((k for k in records if k.key_id == key_id), None)
        if hit is None:
            raise AccessError(f"no key {key_id!r}")
        if hit.revoked_at is None:
            now = datetime.now(timezone.utc).isoformat(timespec="seconds")
            hit = hit.model_copy(update={"revoked_at": now})
            self._write([hit if k.key_id == key_id else k for k in records])
        return hit

    def _write(self, records: list[KeyRecord]) -> None:
        rows = []
        for k in records:
            row = k.model_dump(mode="json")
            row["permissions"] = sorted(row["permissions"])
            rows.append(row)
        text = json.dumps({"format": "certivyn-keys-1", "keys": rows}, indent=2, ensure_ascii=False) + "\n"
        tmp = self.path.with_name(self.path.name + f".{secrets.token_hex(4)}.tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
        os.replace(tmp, self.path)  # never a half-written key file
