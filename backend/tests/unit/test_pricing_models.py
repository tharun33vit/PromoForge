"""Unit tests for pricing output, trace, and conservation-enforced breakdown models."""

import pytest
from pydantic import ValidationError

from app.domain.pricing import (
    AppliedPromotion,
    LinePricingBreakdown,
    OptimalityStatus,
    OptimizationMetadata,
    PricingQuoteResult,
    PricingTrace,
    RejectedPromotion,
    RejectionReason,
    UnitPricingAllocation,
)


class TestPricingModels:
    """Verify trace serialization and strict monetary conservation checks."""

    def test_valid_quote_result_matching_aptos_trace_example(self) -> None:
        quote = PricingQuoteResult(
            currency="USD",
            rule_set_version=12,
            original_total_minor=5000,
            total_discount_minor=1600,
            final_total_minor=3400,
            lines=(
                LinePricingBreakdown(
                    line_id="L1",
                    sku="shirt",
                    quantity=2,
                    unit_price_minor=2000,
                    original_minor=4000,
                    direct_discount_minor=1600,
                    allocated_order_discount_minor=0,
                    total_discount_minor=1600,
                    final_minor=2400,
                    unit_allocations=(
                        UnitPricingAllocation(
                            unit_id="L1:0:shirt",
                            line_id="L1",
                            sku="shirt",
                            original_minor=2000,
                            direct_discount_minor=800,
                            allocated_order_discount_minor=0,
                            total_discount_minor=800,
                            paid_minor=1200,
                        ),
                        UnitPricingAllocation(
                            unit_id="L1:1:shirt",
                            line_id="L1",
                            sku="shirt",
                            original_minor=2000,
                            direct_discount_minor=800,
                            allocated_order_discount_minor=0,
                            total_discount_minor=800,
                            paid_minor=1200,
                        ),
                    ),
                ),
                LinePricingBreakdown(
                    line_id="L2",
                    sku="cap",
                    quantity=1,
                    unit_price_minor=1000,
                    original_minor=1000,
                    direct_discount_minor=0,
                    allocated_order_discount_minor=0,
                    total_discount_minor=0,
                    final_minor=1000,
                    unit_allocations=(
                        UnitPricingAllocation(
                            unit_id="L2:2:cap",
                            line_id="L2",
                            sku="cap",
                            original_minor=1000,
                            direct_discount_minor=0,
                            allocated_order_discount_minor=0,
                            total_discount_minor=0,
                            paid_minor=1000,
                        ),
                    ),
                ),
            ),
            trace=PricingTrace(
                applied=(
                    AppliedPromotion(
                        rule="Y",
                        units=("L1:0:shirt", "L1:1:shirt"),
                        saving=1600,
                    ),
                ),
                rejected=(
                    RejectedPromotion(
                        rule="X",
                        reason=RejectionReason.WORSE_TOTAL,
                    ),
                ),
                version=12,
            ),
            optimization=OptimizationMetadata(
                nodes_explored=5,
                candidates_considered=2,
                pruned_branches=1,
                search_budget=1000,
                optimality_status=OptimalityStatus.OPTIMAL,
            ),
        )
        assert quote.final_total_minor == 3400
        assert quote.trace.version == 12
        assert quote.trace.applied[0].rule == "Y"

    def test_rejects_mismatched_totals_or_versions(self) -> None:
        with pytest.raises(ValidationError):
            PricingQuoteResult(
                currency="USD",
                rule_set_version=12,
                original_total_minor=1000,
                total_discount_minor=334,
                final_total_minor=667,  # wrong final total
                lines=(
                    LinePricingBreakdown(
                        line_id="L1",
                        sku="item",
                        quantity=1,
                        unit_price_minor=1000,
                        original_minor=1000,
                        direct_discount_minor=0,
                        allocated_order_discount_minor=334,
                        total_discount_minor=334,
                        final_minor=666,
                    ),
                ),
                trace=PricingTrace(version=12),
            )

        with pytest.raises(ValidationError):
            PricingQuoteResult(
                currency="USD",
                rule_set_version=12,
                original_total_minor=0,
                total_discount_minor=0,
                final_total_minor=0,
                lines=(),
                trace=PricingTrace(version=13),  # version mismatch
            )

    def test_rejects_unit_discount_exceeding_original(self) -> None:
        with pytest.raises(ValidationError):
            UnitPricingAllocation(
                unit_id="L1:0:a",
                line_id="L1",
                sku="a",
                original_minor=500,
                direct_discount_minor=600,
                allocated_order_discount_minor=0,
                total_discount_minor=600,
                paid_minor=0,
            )
