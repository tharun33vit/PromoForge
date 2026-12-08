"""Deterministic pure-Python engine version and code build identity."""

from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

ENGINE_VERSION = "0.3.0"


@dataclass(frozen=True, slots=True)
class EngineIdentity:
    """Version and source build identity persisted on every pricing quote."""

    engine_version: str
    engine_build_id: str


@lru_cache(maxsize=1)
def get_engine_build_id() -> str:
    """Return a deterministic SHA-256 build fingerprint of pure pricing modules.

    Uses ``PROMOFORGE_ENGINE_BUILD_ID`` if explicitly injected in the runtime
    environment; otherwise computes a reproducible SHA-256 over normalized source
    files in ``app/domain``, ``app/financial``, and ``app/engine``.
    """
    override = os.environ.get("PROMOFORGE_ENGINE_BUILD_ID")
    if override and override.strip():
        return override.strip()

    app_dir = Path(__file__).resolve().parents[1]
    hasher = hashlib.sha256()
    hasher.update(ENGINE_VERSION.encode("utf-8"))
    for subdir in ("domain", "financial", "engine"):
        folder = app_dir / subdir
        for py_file in sorted(folder.rglob("*.py")):
            rel = py_file.relative_to(app_dir).as_posix()
            hasher.update(rel.encode("utf-8"))
            # Normalize CRLF vs LF so Windows host tests and Linux Docker share identical build IDs
            normalized = py_file.read_bytes().replace(b"\r\n", b"\n")
            hasher.update(normalized)
    return hasher.hexdigest()


def get_engine_identity() -> EngineIdentity:
    """Return the active (engine_version, engine_build_id) pair."""
    return EngineIdentity(
        engine_version=ENGINE_VERSION,
        engine_build_id=get_engine_build_id(),
    )
