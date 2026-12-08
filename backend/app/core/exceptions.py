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
