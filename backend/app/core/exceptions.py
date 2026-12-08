"""Domain and financial exception hierarchy for PromoForge."""


class PromoForgeError(Exception):
    """Base exception for all PromoForge domain and financial errors."""


class MoneyError(PromoForgeError):
    """Raised on invalid monetary value, type, or arithmetic operation."""


class CurrencyMismatchError(MoneyError):
    """Raised when combining monetary values with differing currencies."""


class AllocationError(PromoForgeError):
    """Raised when discount allocation inputs violate invariants."""


class RefundValidationError(PromoForgeError):
    """Raised when a return/refund request is invalid or exceeds paid amounts."""


class CartValidationError(PromoForgeError):
    """Raised when cart or cart-item inputs are invalid."""


class RuleValidationError(PromoForgeError):
    """Raised when promotion rule definitions fail validation."""


class NotFoundError(PromoForgeError):
    """Raised when a requested persistent entity does not exist."""


class ConflictError(PromoForgeError):
    """Base error for transactional state or uniqueness conflicts (HTTP 409)."""


class DraftRevisionConflictError(ConflictError):
    """Raised when optimistic draft revision check fails on concurrent edits."""


class RedemptionConflictError(ConflictError):
    """Raised when a customer already holds or confirmed a 30-day promotion claim."""


class ReservationExpiredError(ConflictError):
    """Raised when confirming or using a reservation whose TTL has expired."""


class ReservationStateError(ConflictError):
    """Raised on illegal redemption state transitions (e.g., already released/confirmed)."""


class SnapshotIntegrityError(PromoForgeError):
    """Raised when immutable rule-set hash or snapshot verification fails."""


class ReplayVerificationError(PromoForgeError):
    """Raised when deterministic historical replay diverges from stored quote output."""
