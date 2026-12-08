"""Application service for historical quote retrieval and deterministic replay verification."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy.orm import Session, sessionmaker

from app.core.exceptions import SnapshotIntegrityError
from app.db.models import PricingQuoteModel
from app.db.repositories.quotes import (
    QuoteRepository,
    ReplayVerificationResult,
    _reconstruct_stored_quote,
)
from app.db.repositories.rule_sets import RuleSetRepository
from app.db.session import SessionLocal
from app.domain.pricing import PricingQuoteResult


@dataclass(frozen=True, slots=True)
class RetrievedQuote:
    """Verified persisted quote record and reconstructed pricing result."""

    quote_row: PricingQuoteModel
    quote: PricingQuoteResult


class QuoteService:
    """Retrieves and verifies persisted pricing quotes against immutable historical versions."""

    def __init__(
        self,
        session_factory: sessionmaker[Session] = SessionLocal,
        *,
        quote_repo: QuoteRepository | None = None,
        rule_set_repo: RuleSetRepository | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._rule_set_repo = rule_set_repo or RuleSetRepository()
        self._quote_repo = quote_repo or QuoteRepository(
            rule_set_repo=self._rule_set_repo
        )

    def get_quote(self, quote_id: uuid.UUID) -> RetrievedQuote:
        """Retrieve a persisted quote and verify rule-set version lineage and stored conservation."""
        session = self._session_factory()
        try:
            row = self._quote_repo.get_quote(session, quote_id)
            version_row, _ = self._rule_set_repo.get_version(
                session, version_id=row.rule_set_version_id, verify_hash=True
            )
            if (
                version_row.rule_set_id != row.rule_set_id
                or version_row.version_number != row.rule_set_version_number
            ):
                raise SnapshotIntegrityError(
                    f"PricingQuote {row.id} rule-set/version lineage mismatch"
                )
            quote = _reconstruct_stored_quote(row)
            return RetrievedQuote(quote_row=row, quote=quote)
        finally:
            session.close()

    def replay_quote(
        self,
        quote_id: uuid.UUID,
        *,
        current_engine_version: str | None = None,
        current_build_id: str | None = None,
    ) -> ReplayVerificationResult:
        """Delegate historical replay verification to QuoteRepository without using active pointers."""
        session = self._session_factory()
        try:
            return self._quote_repo.verify_and_replay_quote(
                session,
                quote_id,
                current_engine_version=current_engine_version,
                current_build_id=current_build_id,
            )
        finally:
            session.close()
