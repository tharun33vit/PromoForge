"""Property-based tests for financial invariants and cart unit identity (Hypothesis)."""

from hypothesis import given, settings
from hypothesis import strategies as st

from app.domain.cart import Cart, CartItem
from app.domain.pricing import LinePricingBreakdown, PricingQuoteResult, PricingTrace
from app.financial.allocator import allocate_discount_minor
from app.financial.money import Money, calculate_percentage_discount_minor
from app.financial.refunds import (
    LineReturnRequest,
    calculate_order_return_refund,
)


@st.composite
def _weights_and_discount(draw: st.DrawFn) -> tuple[list[int], int]:
    weights = draw(
        st.lists(st.integers(min_value=0, max_value=100_000), min_size=1, max_size=40)
    )
    total = sum(weights)
    discount = draw(st.integers(min_value=0, max_value=total))
    return weights, discount


@settings(max_examples=250)
@given(data=_weights_and_discount())
def test_allocation_conservation_bounds_and_determinism(
    data: tuple[list[int], int],
) -> None:
    """Largest-remainder allocation conserves sum, respects bounds, and is deterministic."""
    weights, discount = data
    alloc1 = allocate_discount_minor(discount, weights)
    alloc2 = allocate_discount_minor(discount, weights)

    assert alloc1 == alloc2
    assert len(alloc1) == len(weights)
    assert sum(alloc1) == discount
    for alloc, weight in zip(alloc1, weights, strict=True):
        assert 0 <= alloc <= weight
        if weight == 0:
            assert alloc == 0


@settings(max_examples=150)
@given(
    n=st.integers(min_value=1, max_value=30),
    unit_weight=st.integers(min_value=1, max_value=50_000),
    discount=st.integers(min_value=0, max_value=1_500_000),
)
def test_allocation_equal_weights_breaks_ties_to_last_lines(
    n: int, unit_weight: int, discount: int
) -> None:
    """When all weights are equal, ties must favor later indices (non-decreasing)."""
    total = n * unit_weight
    capped_discount = min(discount, total)
    alloc = allocate_discount_minor(capped_discount, [unit_weight] * n)
    assert sum(alloc) == capped_discount
    assert alloc == sorted(alloc)


@settings(max_examples=200)
@given(
    amount=st.integers(min_value=0, max_value=1_000_000),
    bps=st.integers(min_value=0, max_value=10_000),
)
def test_percentage_discount_never_negative_or_exceeds_amount(
    amount: int, bps: int
) -> None:
    """Percentage discount always stays within [0, amount]."""
    disc = calculate_percentage_discount_minor(amount, bps)
    assert 0 <= disc <= amount
    assert Money(amount, "USD") - Money(disc, "USD") == Money(amount - disc, "USD")


@settings(max_examples=150)
@given(
    specs=st.lists(
        st.tuples(
            st.sampled_from(["shirt", "cap", "shoe", "hat"]),
            st.integers(min_value=1, max_value=10),
            st.integers(min_value=0, max_value=20_000),
        ),
        min_size=0,
        max_size=20,
    )
)
def test_cart_unit_ids_are_always_unique_and_conserve_subtotal(
    specs: list[tuple[str, int, int]],
) -> None:
    """Cart unit expansion guarantees unique unit_ids even with repeated SKUs."""
    items = tuple(
        CartItem(
            line_id=f"L{idx + 1}",
            sku=sku,
            category="cat",
            quantity=qty,
            unit_price_minor=price,
        )
        for idx, (sku, qty, price) in enumerate(specs)
    )
    cart = Cart(currency="USD", items=items)
    units = cart.units
    assert len(units) == sum(qty for _, qty, _ in specs)
    assert len({u.unit_id for u in units}) == len(units)
    assert [u.unit_index for u in units] == list(range(len(units)))
    assert sum(u.unit_price_minor for u in units) == cart.subtotal_minor


@settings(max_examples=150)
@given(
    line_specs=st.lists(
        st.tuples(
            st.integers(min_value=1, max_value=6),
            st.integers(min_value=0, max_value=10_000),
        ),
        min_size=1,
        max_size=10,
    ),
    order_discount_ratio_bps=st.integers(min_value=0, max_value=10_000),
    seed=st.integers(min_value=0, max_value=10_000),
)
def test_sequential_partial_returns_conserve_exact_paid_total(
    line_specs: list[tuple[int, int]],
    order_discount_ratio_bps: int,
    seed: int,
) -> None:
    """Returning all units sequentially in arbitrary line order refunds exact final_total."""
    line_subtotals = [qty * price for qty, price in line_specs]
    original_total = sum(line_subtotals)
    order_discount = calculate_percentage_discount_minor(
        original_total, order_discount_ratio_bps
    )
    allocations = allocate_discount_minor(order_discount, line_subtotals)

    lines = tuple(
        LinePricingBreakdown(
            line_id=f"L{idx + 1}",
            sku=f"sku-{idx + 1}",
            quantity=qty,
            unit_price_minor=price,
            original_minor=qty * price,
            direct_discount_minor=0,
            allocated_order_discount_minor=alloc,
            total_discount_minor=alloc,
            final_minor=(qty * price) - alloc,
        )
        for idx, ((qty, price), alloc) in enumerate(
            zip(line_specs, allocations, strict=True)
        )
    )
    quote = PricingQuoteResult(
        currency="USD",
        rule_set_version=1,
        original_total_minor=original_total,
        total_discount_minor=order_discount,
        final_total_minor=original_total - order_discount,
        lines=lines,
        trace=PricingTrace(version=1),
    )

    # Rotate line order deterministically using seed and return 1 unit at a time
    order = list(range(len(lines)))
    if len(order) > 1:
        shift = seed % len(order)
        order = order[shift:] + order[:shift]

    claimed: set[str] = set()
    total_refunded = 0
    for idx in order:
        line = lines[idx]
        for _ in range(line.quantity):
            res = calculate_order_return_refund(
                quote,
                [LineReturnRequest(line_id=line.line_id, quantity=1)],
                already_returned_unit_ids=frozenset(claimed),
            )
            assert res.total_refund_minor >= 0
            total_refunded += res.total_refund_minor
            claimed.update(res.line_refunds[0].returned_unit_ids)

    assert total_refunded == quote.final_total_minor
