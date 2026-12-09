import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { QuoteResultSection } from "./QuoteResultSection";
import { normalizeQuoteForDisplay } from "./pricingValidation";
import { mapRejectionReason } from "./traceHelpers";
import type { PersistedQuoteResponse, PromotionRule } from "../../types/api";

function buildRichPersistedQuote(): PersistedQuoteResponse {
  return {
    quote_id: "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
    rule_set_id: "rs-1",
    rule_set_version_id: "ver-uuid-4",
    rule_set_version: 4,
    currency: "USD",
    cart_input: {
      currency: "USD",
      items: [
        {
          line_id: "L1",
          sku: "SHIRT-A",
          category: "apparel",
          quantity: 1,
          unit_price_minor: 2000,
        },
        {
          line_id: "L2",
          sku: "PANTS-B",
          category: "apparel",
          quantity: 2,
          unit_price_minor: 1500,
        },
      ],
    },
    customer_context: {
      customer_id: "cust-99",
      branch_id: "NYC-1",
      monthly_visit_count: 1,
      redeemed_rule_ids_30d: ["PROMO_30D"],
    },
    evaluated_at: "2026-12-08T14:00:00Z",
    created_at: "2026-12-08T14:00:01Z",
    engine_version: "0.3.2",
    engine_build_id: "build-sha-998877",
    optimizer_config: {
      max_nodes: 5000,
      max_time_ms: 25.0,
      max_candidates_per_rule: 1024,
      max_total_candidates: 4096,
      enable_decomposition: true,
    },
    is_search_space_complete: false,
    termination_reason: "NODE_LIMIT",
    quote: {
      currency: "USD",
      rule_set_version: 4,
      original_total_minor: 5000,
      total_discount_minor: 1300,
      final_total_minor: 3700,
      lines: [
        {
          line_id: "L1",
          sku: "SHIRT-A",
          quantity: 1,
          unit_price_minor: 2000,
          original_minor: 2000,
          direct_discount_minor: 400,
          allocated_order_discount_minor: 200,
          total_discount_minor: 600,
          final_minor: 1400,
          unit_allocations: [
            {
              unit_id: "L1:0:SHIRT-A",
              line_id: "L1",
              sku: "SHIRT-A",
              original_minor: 2000,
              direct_discount_minor: 400,
              allocated_order_discount_minor: 200,
              total_discount_minor: 600,
              paid_minor: 1400,
            },
          ],
        },
        {
          line_id: "L2",
          sku: "PANTS-B",
          quantity: 2,
          unit_price_minor: 1500,
          original_minor: 3000,
          direct_discount_minor: 300,
          allocated_order_discount_minor: 400,
          total_discount_minor: 700,
          final_minor: 2300,
          unit_allocations: [
            {
              unit_id: "L2:1:PANTS-B",
              line_id: "L2",
              sku: "PANTS-B",
              original_minor: 1500,
              direct_discount_minor: 150,
              allocated_order_discount_minor: 200,
              total_discount_minor: 350,
              paid_minor: 1150,
            },
            {
              unit_id: "L2:2:PANTS-B",
              line_id: "L2",
              sku: "PANTS-B",
              original_minor: 1500,
              direct_discount_minor: 150,
              allocated_order_discount_minor: 200,
              total_discount_minor: 350,
              paid_minor: 1150,
            },
          ],
        },
      ],
      trace: {
        version: 4,
        applied: [
          {
            rule: "ITEM_SHIRT_400",
            units: ["L1:0:SHIRT-A"],
            saving: 400,
          },
          {
            rule: "PANTS_10PCT",
            units: ["L2:1:PANTS-B", "L2:2:PANTS-B"],
            saving: 300,
          },
          {
            rule: "ORDER_600",
            units: ["L1:0:SHIRT-A", "L2:1:PANTS-B", "L2:2:PANTS-B"],
            saving: 600,
          },
        ],
        rejected: [
          { rule: "ALT_BUNDLE", reason: "worse_total" },
          { rule: "COMPETING_GRP", reason: "exclusive_with ITEM_SHIRT_400" },
          { rule: "PROMO_30D", reason: "already_redeemed_30d" },
          { rule: "VIP_5TH", reason: "visit_mismatch" },
          { rule: "FUTURE_RULE", reason: "future_custom_reason_code" },
        ],
      },
      optimization: {
        nodes_explored: 5000,
        candidates_considered: 18,
        pruned_branches: 120,
        search_budget: 5000,
        optimality_status: "BUDGET_EXHAUSTED",
        best_lower_bound_minor: 3500,
        optimality_gap_minor: 200,
        elapsed_ms: 19.45,
      },
    },
  };
}

function buildSnapshotRules(): PromotionRule[] {
  return [
    {
      rule_id: "ITEM_SHIRT_400",
      name: "Shirt Fixed $4",
      currency: "USD",
      priority: 200,
      stackable: false,
      rule_type: "fixed",
      target_scope: "item",
      targets: ["SHIRT-A"],
      amount_minor: 400,
    },
    {
      rule_id: "PANTS_10PCT",
      name: "10% Off Pants",
      currency: "USD",
      priority: 150,
      stackable: true,
      rule_type: "percentage",
      target_scope: "item",
      targets: ["PANTS-B"],
      percent_bps: 1000,
    },
    {
      rule_id: "ORDER_600",
      name: "$6 Order Threshold",
      currency: "USD",
      priority: 50,
      stackable: true,
      rule_type: "order_spend_threshold",
      threshold_minor: 3000,
      reward: { kind: "fixed", amount_minor: 600 },
    },
    {
      rule_id: "COMPETING_GRP",
      name: "Competing Group Offer",
      currency: "USD",
      priority: 120,
      stackable: false,
      exclusivity_group: "SHIRT_DEAL",
      rule_type: "fixed",
      target_scope: "item",
      targets: ["SHIRT-A"],
      amount_minor: 300,
    },
  ];
}

describe("Phase 6D Optimization Trace and Decision Transparency", () => {
  it("maps known rejection reason codes accurately and preserves unknown codes safely", () => {
    const excl = mapRejectionReason("exclusive_with WINNER_99");
    expect(excl.category).toBe("optimization_conflict");
    expect(excl.relatedRuleId).toBe("WINNER_99");
    expect(excl.explanation).toContain("WINNER_99");

    expect(mapRejectionReason("worse_total").category).toBe("optimization_conflict");
    expect(mapRejectionReason("unit_conflict").category).toBe("optimization_conflict");
    expect(mapRejectionReason("already_redeemed_30d").category).toBe("ineligible");
    expect(mapRejectionReason("below_threshold").category).toBe("ineligible");
    expect(mapRejectionReason("no_matching_units").category).toBe("ineligible");
    expect(mapRejectionReason("visit_mismatch").category).toBe("ineligible");
    expect(mapRejectionReason("inactive").category).toBe("ineligible");
    expect(mapRejectionReason("outside_validity_window").category).toBe("ineligible");
    expect(mapRejectionReason("zero_saving").category).toBe("ineligible");
    expect(mapRejectionReason("budget_exhausted").category).toBe("budget");

    const unknown = mapRejectionReason("proprietary_future_code");
    expect(unknown.category).toBe("unknown");
    expect(unknown.code).toBe("proprietary_future_code");
    expect(unknown.rawReason).toBe("proprietary_future_code");
  });

  it("renders multiple applied/rejected promotions, expandable units, non-optimal status, provenance, and replay divergence", () => {
    const pq = buildRichPersistedQuote();
    const displayModel = normalizeQuoteForDisplay({ persistedQuote: pq });
    expect(displayModel).not.toBeNull();

    render(
      <QuoteResultSection
        quote={{ ...displayModel!, ruleSetCode: "fall-2026" }}
        optimizerConfig={pq.optimizer_config}
        snapshotRules={buildSnapshotRules()}
        replayResponse={{
          quote_id: pq.quote_id,
          verification_status: "REPLAY_DIVERGENCE_DETECTED",
          rule_set_id: pq.rule_set_id,
          rule_set_version_id: pq.rule_set_version_id,
          rule_set_version: pq.rule_set_version,
          termination_reason: "NODE_LIMIT",
          stored_engine_version: pq.engine_version,
          stored_engine_build_id: pq.engine_build_id,
          quote: pq.quote,
          recomputed_quote: null,
          mismatch_details: "final_total_minor, trace",
        }}
        isReplaying={false}
        onReplayQuote={vi.fn()}
      />
    );

    // Non-optimal termination must NEVER be presented as proven optimal
    expect(
      screen.getByText(/BUDGET_EXHAUSTED — Best Found Within Search Budget \(Not Proven Optimal\)/i)
    ).toBeInTheDocument();
    expect(screen.getByText("5000 / 5000")).toBeInTheDocument();
    expect(screen.getByText("19.45 ms")).toBeInTheDocument();

    // Replay divergence details surfaced
    expect(screen.getByText("REPLAY_DIVERGENCE_DETECTED")).toBeInTheDocument();
    expect(screen.getByText("final_total_minor, trace")).toBeInTheDocument();

    // Expandable technical telemetry & provenance
    expect(screen.queryByTestId("technical-provenance-panel")).not.toBeInTheDocument();
    fireEvent.click(
      screen.getByRole("button", { name: "Technical Telemetry & Provenance" })
    );
    const techPanel = screen.getByTestId("technical-provenance-panel");
    expect(within(techPanel).getByText("build-sha-998877")).toBeInTheDocument();
    expect(within(techPanel).getByText("ver-uuid-4")).toBeInTheDocument();
    expect(within(techPanel).getByText("120")).toBeInTheDocument();
    expect(within(techPanel).getByText("$35.00 (3500)")).toBeInTheDocument();
    expect(within(techPanel).getByText("$2.00 (200)")).toBeInTheDocument();

    // Expand Unit Allocation Inspector for Line L2
    expect(screen.queryByTestId("unit-allocations-L2")).not.toBeInTheDocument();
    fireEvent.click(
      screen.getByRole("button", { name: "Inspect unit allocations for line L2" })
    );
    const unitPanel = screen.getByTestId("unit-allocations-L2");
    expect(within(unitPanel).getByText("L2:1:PANTS-B")).toBeInTheDocument();
    expect(within(unitPanel).getByText("L2:2:PANTS-B")).toBeInTheDocument();

    // Applied promotion details + expandable unit IDs
    expect(screen.getByText("Applied Promotions (3)")).toBeInTheDocument();
    expect(screen.getByText("Shirt Fixed $4")).toBeInTheDocument();
    fireEvent.click(
      screen.getByRole("button", {
        name: "Toggle affected units for PANTS_10PCT",
      })
    );
    expect(screen.getByText("Attributed Unit Identifiers (2)")).toBeInTheDocument();

    // Rejected candidates distinction & unknown code fallback
    expect(screen.getByText("Rejected Candidates (5)")).toBeInTheDocument();
    expect(screen.getByText("2 selection / conflict")).toBeInTheDocument();
    expect(screen.getByText("2 ineligible / unmet")).toBeInTheDocument();
    expect(screen.getByText("future_custom_reason_code")).toBeInTheDocument();
  });

  it("renders OPTIMAL proven status cleanly and handles empty trace sections", () => {
    const pq = buildRichPersistedQuote();
    const optimalQuote = normalizeQuoteForDisplay({
      persistedQuote: {
        ...pq,
        is_search_space_complete: true,
        termination_reason: "NONE",
        quote: {
          ...pq.quote,
          total_discount_minor: 0,
          final_total_minor: 5000,
          trace: { version: 4, applied: [], rejected: [] },
          optimization: {
            nodes_explored: 1,
            candidates_considered: 0,
            pruned_branches: 0,
            search_budget: 10000,
            optimality_status: "OPTIMAL",
            best_lower_bound_minor: 5000,
            optimality_gap_minor: 0,
            elapsed_ms: 0.25,
          },
        },
      },
    });

    render(
      <QuoteResultSection
        quote={optimalQuote!}
        replayResponse={null}
        isReplaying={false}
        onReplayQuote={vi.fn()}
      />
    );

    expect(
      screen.getByText(/OPTIMAL — Proven Optimal Result/i)
    ).toBeInTheDocument();
    expect(
      screen.getByText("No promotions applied to this cart.")
    ).toBeInTheDocument();
    expect(
      screen.getByText("No rejected candidate rules recorded in trace.")
    ).toBeInTheDocument();
  });
});
