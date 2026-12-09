import {
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import App from "../../app/App";
import { ApiClient } from "../../lib/api";
import { parseMajorDecimalToMinor } from "./pricingValidation";

function jsonResponse(body: unknown, status: number = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function buildHealthPayload() {
  return {
    status: "ok",
    service: "PromoForge",
    environment: "test",
    database: "ok",
    sweeper_enabled: false,
    sweeper_running: false,
    cached_rule_sets: 2,
  };
}

function buildSampleRuleSets() {
  return {
    total: 2,
    limit: 200,
    offset: 0,
    rule_sets: [
      {
        id: "rs-usd-id",
        code: "spring-usd",
        name: "Spring USD",
        currency: "USD",
        draft_revision: 1,
        next_version_number: 2,
        draft_rules: [],
        active_version: {
          active_version_id: "ver-usd-1",
          active_version_number: 1,
          published_at: "2026-12-08T10:00:00Z",
          published_by: "admin",
        },
        created_at: "2026-12-08T09:00:00Z",
        updated_at: "2026-12-08T10:00:00Z",
      },
      {
        id: "rs-eur-id",
        code: "eu-winter",
        name: "EU Winter",
        currency: "EUR",
        draft_revision: 1,
        next_version_number: 2,
        draft_rules: [],
        active_version: {
          active_version_id: "ver-eur-1",
          active_version_number: 2,
          published_at: "2026-12-08T10:30:00Z",
          published_by: "admin",
        },
        created_at: "2026-12-08T09:00:00Z",
        updated_at: "2026-12-08T10:30:00Z",
      },
    ],
  };
}

const SAMPLE_QUOTE_ID = "11111111-1111-4111-8111-111111111111";

function buildLiveQuotePayload() {
  return {
    quote_id: SAMPLE_QUOTE_ID,
    rule_set_id: "rs-eur-id",
    rule_set_code: "eu-winter",
    rule_set_version_id: "ver-eur-1",
    rule_set_version: 2,
    currency: "EUR",
    evaluated_at: "2026-12-08T12:00:00Z",
    created_at: "2026-12-08T12:00:00Z",
    original_total_minor: 5000,
    total_discount_minor: 1200,
    final_total_minor: 3800,
    lines: [
      {
        line_id: "L1",
        sku: "JACKET-1",
        quantity: 1,
        unit_price_minor: 3000,
        original_minor: 3000,
        direct_discount_minor: 600,
        allocated_order_discount_minor: 300,
        total_discount_minor: 900,
        final_minor: 2100,
        unit_allocations: [
          {
            unit_id: "L1:0:JACKET-1",
            line_id: "L1",
            sku: "JACKET-1",
            original_minor: 3000,
            direct_discount_minor: 600,
            allocated_order_discount_minor: 300,
            total_discount_minor: 900,
            paid_minor: 2100,
          },
        ],
      },
      {
        line_id: "L2",
        sku: "SOCKS-1",
        quantity: 2,
        unit_price_minor: 1000,
        original_minor: 2000,
        direct_discount_minor: 0,
        allocated_order_discount_minor: 300,
        total_discount_minor: 300,
        final_minor: 1700,
        unit_allocations: [
          {
            unit_id: "L2:1:SOCKS-1",
            line_id: "L2",
            sku: "SOCKS-1",
            original_minor: 1000,
            direct_discount_minor: 0,
            allocated_order_discount_minor: 150,
            total_discount_minor: 150,
            paid_minor: 850,
          },
          {
            unit_id: "L2:2:SOCKS-1",
            line_id: "L2",
            sku: "SOCKS-1",
            original_minor: 1000,
            direct_discount_minor: 0,
            allocated_order_discount_minor: 150,
            total_discount_minor: 150,
            paid_minor: 850,
          },
        ],
      },
    ],
    trace: {
      version: 2,
      applied: [
        { rule: "PCT_20_JACKET", units: ["L1:0:JACKET-1"], saving: 600 },
        { rule: "ORDER_SAVE_600", units: [], saving: 600 },
      ],
      rejected: [{ rule: "EXPIRED_OFFER", reason: "outside_validity_window" }],
    },
    optimization: {
      nodes_explored: 14,
      candidates_considered: 2,
      pruned_branches: 3,
      search_budget: 10000,
      optimality_status: "OPTIMAL",
      best_lower_bound_minor: 3800,
      optimality_gap_minor: 0,
      elapsed_ms: 1.42,
    },
    is_search_space_complete: true,
    termination_reason: "NONE",
  };
}

describe("Phase 6C Shopping Cart and Pricing Simulator", () => {
  beforeEach(() => {
    window.history.replaceState({}, "", "/");
  });

  afterEach(() => {
    window.history.replaceState({}, "", "/");
  });

  it("parses decimal currency inputs strictly into integer minor units without floats", () => {
    expect(parseMajorDecimalToMinor("19.99")).toEqual({ ok: true, minor: 1999 });
    expect(parseMajorDecimalToMinor("20")).toEqual({ ok: true, minor: 2000 });
    expect(parseMajorDecimalToMinor("12.5")).toEqual({ ok: true, minor: 1250 });
    expect(parseMajorDecimalToMinor("0.00")).toEqual({ ok: true, minor: 0 });
    expect(parseMajorDecimalToMinor("-5.00").ok).toBe(false);
    expect(parseMajorDecimalToMinor("12.345").ok).toBe(false);
    expect(parseMajorDecimalToMinor("abc").ok).toBe(false);
  });

  it("supports ruleset switching, cart line add/remove validation, quote submission, duplicate-submit guard, and line breakdown", async () => {
    let quotePostCalls = 0;
    const captured: { payload: Record<string, unknown> | null } = {
      payload: null,
    };
    const deferredQuote: { resolve?: (resp: Response) => void } = {};

    const client = new ApiClient({
      baseUrl: "http://localhost:8000/api/v1",
      fetchImpl: vi.fn((input, init) => {
        const url = typeof input === "string" ? input : input.toString();
        if (url.endsWith("/health") || url.endsWith("/ready")) {
          return Promise.resolve(jsonResponse(buildHealthPayload()));
        }
        if (url.includes("/rule-sets?")) {
          return Promise.resolve(jsonResponse(buildSampleRuleSets()));
        }
        if (url.endsWith("/pricing/quote") && init?.method === "POST") {
          quotePostCalls += 1;
          captured.payload = JSON.parse(String(init.body)) as Record<
            string,
            unknown
          >;
          return new Promise<Response>((resolve) => {
            deferredQuote.resolve = resolve;
          });
        }
        return Promise.resolve(jsonResponse({}, 404));
      }),
    });

    render(<App client={client} initialRouteId="pricing" pollIntervalMs={null} />);

    // Wait for rule sets selector to load and switch from spring-usd to eu-winter -> syncs EUR
    await waitFor(() => {
      expect(screen.getByLabelText(/Rule Set/i)).toHaveValue("spring-usd");
    });
    fireEvent.change(screen.getByLabelText(/Rule Set/i), {
      target: { value: "eu-winter" },
    });
    expect(screen.getByLabelText(/Cart Currency/i)).toHaveValue("EUR");

    // Empty cart state when removing initial line, then restore with 2 lines
    fireEvent.click(screen.getByRole("button", { name: "Remove cart line L1" }));
    expect(screen.getByText("Your simulated cart is empty")).toBeInTheDocument();

    fireEvent.click(screen.getAllByRole("button", { name: "Add Cart Line" })[0]);
    fireEvent.click(screen.getAllByRole("button", { name: "Add Cart Line" })[0]);

    // Fill line 1 with invalid negative price first -> blocks request
    const row0 = screen.getByTestId("cart-line-0");
    fireEvent.change(within(row0).getByLabelText(/SKU/i), {
      target: { value: "JACKET-1" },
    });
    fireEvent.change(within(row0).getByLabelText(/Category/i), {
      target: { value: "outerwear" },
    });
    fireEvent.change(within(row0).getByLabelText(/Unit Price/i), {
      target: { value: "-10.00" },
    });

    const row1 = screen.getByTestId("cart-line-1");
    fireEvent.change(within(row1).getByLabelText(/SKU/i), {
      target: { value: "SOCKS-1" },
    });
    fireEvent.change(within(row1).getByLabelText(/Category/i), {
      target: { value: "accessories" },
    });
    fireEvent.change(within(row1).getByLabelText(/Quantity/i), {
      target: { value: "2" },
    });
    fireEvent.change(within(row1).getByLabelText(/Unit Price/i), {
      target: { value: "10.00" },
    });

    fireEvent.click(
      screen.getByRole("button", { name: "Calculate Optimal Quote" })
    );
    expect(
      screen.getByText(
        "Enter a non-negative amount with up to 2 decimal places."
      )
    ).toBeInTheDocument();
    expect(quotePostCalls).toBe(0);

    // Fix price to 30.00 (3000 minor) -> submit -> verify no uiKey sent & duplicate click blocked
    fireEvent.change(within(row0).getByLabelText(/Unit Price/i), {
      target: { value: "30.00" },
    });
    fireEvent.click(
      screen.getByRole("button", { name: "Calculate Optimal Quote" })
    );

    await waitFor(() => {
      expect(quotePostCalls).toBe(1);
    });
    const busyBtn = screen.getByRole("button", { name: "Calculating Quote…" });
    expect(busyBtn).toBeDisabled();
    fireEvent.click(busyBtn);
    expect(quotePostCalls).toBe(1);

    // Inspect serialized payload (no uiKey, integer minor units)
    expect(captured.payload).toMatchObject({
      rule_set_code: "eu-winter",
      cart: {
        currency: "EUR",
        items: [
          {
            line_id: "L2",
            sku: "JACKET-1",
            category: "outerwear",
            quantity: 1,
            unit_price_minor: 3000,
          },
          {
            line_id: "L3",
            sku: "SOCKS-1",
            category: "accessories",
            quantity: 2,
            unit_price_minor: 1000,
          },
        ],
      },
      customer: { customer_id: "cust-1", monthly_visit_count: 1 },
    });
    const serializedItems = (
      captured.payload as { cart: { items: Array<Record<string, unknown>> } }
    ).cart.items;
    expect("uiKey" in serializedItems[0]).toBe(false);

    deferredQuote.resolve?.(jsonResponse(buildLiveQuotePayload()));

    // Quote summary & line breakdown render exact backend results
    const resultSection = await screen.findByTestId("quote-result-section");
    expect(
      within(resultSection).getByTestId("final-payable-amount")
    ).toHaveTextContent("38.00");
    expect(
      within(resultSection).getByText("Line-Level Financial Allocation Breakdown")
    ).toBeInTheDocument();
    expect(within(resultSection).getAllByText("PCT_20_JACKET")).toHaveLength(
      2
    );
    expect(
      within(resultSection).getByText("outside_validity_window")
    ).toBeInTheDocument();
  }, 15000);

  it("handles backend 422 validation errors and lookup/replay workflows including historical mismatch semantics", async () => {
    const missingId = "99999999-9999-4999-8999-999999999999";
    let failQuoteSubmit = true;
    let replayKind: "exact" | "engine_mismatch" = "exact";

    const persistedPayload = {
      quote_id: SAMPLE_QUOTE_ID,
      rule_set_id: "rs-eur-id",
      rule_set_version_id: "ver-eur-1",
      rule_set_version: 2,
      currency: "EUR",
      cart_input: {
        currency: "EUR",
        items: [
          {
            line_id: "L1",
            sku: "JACKET-1",
            category: "outerwear",
            quantity: 1,
            unit_price_minor: 3000,
          },
          {
            line_id: "L2",
            sku: "SOCKS-1",
            category: "accessories",
            quantity: 2,
            unit_price_minor: 1000,
          },
        ],
      },
      customer_context: {
        customer_id: "cust-1",
        branch_id: null,
        monthly_visit_count: 1,
        redeemed_rule_ids_30d: [],
      },
      evaluated_at: "2026-12-08T12:00:00Z",
      created_at: "2026-12-08T12:00:00Z",
      engine_version: "0.3.0",
      engine_build_id: "build-abc123",
      optimizer_config: {
        max_nodes: 10000,
        max_time_ms: null,
        max_candidates_per_rule: 1024,
        max_total_candidates: 4096,
        enable_decomposition: true,
      },
      is_search_space_complete: true,
      termination_reason: "NONE",
      quote: {
        currency: "EUR",
        rule_set_version: 2,
        original_total_minor: 5000,
        total_discount_minor: 1200,
        final_total_minor: 3800,
        lines: buildLiveQuotePayload().lines,
        trace: buildLiveQuotePayload().trace,
        optimization: buildLiveQuotePayload().optimization,
      },
    };

    const client = new ApiClient({
      baseUrl: "http://localhost:8000/api/v1",
      fetchImpl: vi.fn(async (input, init) => {
        const url = typeof input === "string" ? input : input.toString();
        if (url.endsWith("/health") || url.endsWith("/ready")) {
          return jsonResponse(buildHealthPayload());
        }
        if (url.includes("/rule-sets?")) {
          return jsonResponse(buildSampleRuleSets());
        }
        if (url.endsWith("/pricing/quote") && init?.method === "POST") {
          if (failQuoteSubmit) {
            return jsonResponse(
              {
                error: {
                  code: "CURRENCY_MISMATCH",
                  message: "Cart currency USD does not match active rule set currency EUR",
                  details: null,
                },
              },
              422
            );
          }
          return jsonResponse(buildLiveQuotePayload());
        }
        if (url.endsWith(`/pricing/quotes/${missingId}`)) {
          return jsonResponse(
            {
              error: {
                code: "NOT_FOUND",
                message: `PricingQuote ${missingId} not found`,
                details: null,
              },
            },
            404
          );
        }
        if (url.endsWith(`/pricing/quotes/${SAMPLE_QUOTE_ID}`)) {
          return jsonResponse(persistedPayload);
        }
        if (url.endsWith(`/pricing/quotes/${SAMPLE_QUOTE_ID}/replay`)) {
          return jsonResponse({
            quote_id: SAMPLE_QUOTE_ID,
            verification_status:
              replayKind === "exact"
                ? "REPLAY_EXACT_MATCH"
                : "STORED_SNAPSHOT_VERIFIED_ENGINE_MISMATCH",
            rule_set_id: "rs-eur-id",
            rule_set_version_id: "ver-eur-1",
            rule_set_version: 2,
            termination_reason: "NONE",
            stored_engine_version: "0.3.0",
            stored_engine_build_id: "build-abc123",
            quote: persistedPayload.quote,
            recomputed_quote:
              replayKind === "exact" ? persistedPayload.quote : null,
            mismatch_details: null,
          });
        }
        return jsonResponse({}, 404);
      }),
    });

    render(<App client={client} initialRouteId="pricing" pollIntervalMs={null} />);
    await waitFor(() => {
      expect(screen.getByLabelText(/Rule Set/i)).toHaveValue("spring-usd");
    });

    // Backend 422 error surfaced cleanly
    const row0 = screen.getByTestId("cart-line-0");
    fireEvent.change(within(row0).getByLabelText(/SKU/i), {
      target: { value: "JACKET-1" },
    });
    fireEvent.change(within(row0).getByLabelText(/Category/i), {
      target: { value: "outerwear" },
    });
    fireEvent.click(
      screen.getByRole("button", { name: "Calculate Optimal Quote" })
    );
    await waitFor(() => {
      expect(screen.getByText("Validation Error (422)")).toBeInTheDocument();
    });
    failQuoteSubmit = false;

    // Lookup missing quote -> 404
    const lookupInput = screen.getByLabelText("Quote ID (UUID)");
    fireEvent.change(lookupInput, { target: { value: missingId } });
    fireEvent.click(screen.getByRole("button", { name: "Retrieve Quote" }));
    await waitFor(() => {
      expect(screen.getByText("Resource Not Found (404)")).toBeInTheDocument();
    });

    // Lookup existing persisted quote -> loads categories from persisted cart_input
    fireEvent.change(lookupInput, { target: { value: SAMPLE_QUOTE_ID } });
    fireEvent.click(screen.getByRole("button", { name: "Retrieve Quote" }));
    const result = await screen.findByTestId("quote-result-section");
    expect(
      within(result).getByText("Retrieved Stored Quote")
    ).toBeInTheDocument();
    expect(within(result).getByText("outerwear")).toBeInTheDocument();

    // Replay exact match
    fireEvent.click(within(result).getByRole("button", { name: "Replay Quote" }));
    await waitFor(() => {
      expect(screen.getByText("REPLAY_EXACT_MATCH")).toBeInTheDocument();
    });

    // Replay historical engine mismatch (explains snapshot verification without claiming fresh calculation)
    replayKind = "engine_mismatch";
    fireEvent.click(within(result).getByRole("button", { name: "Replay Quote" }));
    await waitFor(() => {
      expect(
        screen.getByText("STORED_SNAPSHOT_VERIFIED_ENGINE_MISMATCH")
      ).toBeInTheDocument();
    });
    expect(
      screen.getByText(/without substituting current calculation behavior/i)
    ).toBeInTheDocument();
  }, 15000);
});
