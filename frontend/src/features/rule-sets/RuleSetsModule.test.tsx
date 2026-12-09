import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import App from "../../app/App";
import { ApiClient } from "../../lib/api";
import type { PromotionRule, RuleSetDetailResponse } from "../../types/api";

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
    cached_rule_sets: 1,
  };
}

function allSixPromotionRules(): PromotionRule[] {
  return [
    {
      rule_id: "R_PCT",
      name: "Percent Apparel",
      currency: "USD",
      priority: 100,
      stackable: false,
      rule_type: "percentage",
      target_scope: "category",
      targets: ["apparel"],
      percent_bps: 1500,
      customer_eligibility: { nth_visit_in_month: null, once_per_30_days: false },
      validity: { active: true, valid_from: null, valid_until: null },
    },
    {
      rule_id: "R_FIX",
      name: "Fixed Shirt",
      currency: "USD",
      priority: 90,
      stackable: true,
      rule_type: "fixed",
      target_scope: "item",
      targets: ["SHIRT-1"],
      amount_minor: 500,
      customer_eligibility: { nth_visit_in_month: null, once_per_30_days: true },
      validity: { active: true, valid_from: null, valid_until: null },
    },
    {
      rule_id: "R_BXGY",
      name: "Buy 2 Get 1 Hat",
      currency: "USD",
      priority: 80,
      stackable: false,
      rule_type: "buy_x_get_y",
      buy_scope: "item",
      buy_targets: ["HAT-1"],
      buy_quantity: 2,
      get_scope: "item",
      get_targets: ["HAT-1"],
      get_quantity: 1,
      customer_eligibility: { nth_visit_in_month: null, once_per_30_days: false },
      validity: { active: true, valid_from: null, valid_until: null },
    },
    {
      rule_id: "R_BUNDLE",
      name: "Outfit Bundle",
      currency: "USD",
      priority: 70,
      stackable: false,
      rule_type: "bundle_price",
      components: [
        { target_scope: "item", target: "SHIRT-1", quantity: 1 },
        { target_scope: "item", target: "HAT-1", quantity: 1 },
      ],
      bundle_price_minor: 2500,
      customer_eligibility: { nth_visit_in_month: null, once_per_30_days: false },
      validity: { active: true, valid_from: null, valid_until: null },
    },
    {
      rule_id: "R_THRESHOLD",
      name: "Spend 50 Get 10",
      currency: "USD",
      priority: 60,
      stackable: true,
      rule_type: "order_spend_threshold",
      threshold_minor: 5000,
      reward: { kind: "fixed", amount_minor: 1000 },
      customer_eligibility: { nth_visit_in_month: null, once_per_30_days: false },
      validity: { active: true, valid_from: null, valid_until: null },
    },
    {
      rule_id: "R_NTH",
      name: "3rd Visit Reward",
      currency: "USD",
      priority: 50,
      stackable: true,
      rule_type: "nth_visit",
      nth_visit: 3,
      reward: { kind: "percentage", percent_bps: 1000 },
      customer_eligibility: { nth_visit_in_month: 3, once_per_30_days: false },
      validity: { active: true, valid_from: null, valid_until: null },
    },
  ];
}

function makeSampleRuleSet(
  code: string = "spring-2027",
  overrides: Partial<RuleSetDetailResponse> = {}
): RuleSetDetailResponse {
  return {
    id: "11111111-1111-1111-1111-111111111111",
    code,
    name: "Spring Storewide",
    currency: "USD",
    draft_revision: 1,
    next_version_number: 2,
    draft_rules: [],
    active_version: {
      active_version_id: "22222222-2222-2222-2222-222222222222",
      active_version_number: 1,
      published_at: "2026-12-08T10:00:00Z",
      published_by: "admin",
    },
    created_at: "2026-12-08T09:00:00Z",
    updated_at: "2026-12-08T10:00:00Z",
    ...overrides,
  };
}

describe("Phase 6B Ruleset Management Module", () => {
  beforeEach(() => {
    window.history.replaceState({}, "", "/");
  });

  afterEach(() => {
    window.history.replaceState({}, "", "/");
  });

  it("renders ruleset listing, loading skeleton, empty catalog, error retry, and pagination", async () => {
    let failList = true;
    const requestedUrls: string[] = [];

    const client = new ApiClient({
      baseUrl: "http://localhost:8000/api/v1",
      fetchImpl: vi.fn(async (input) => {
        const url = typeof input === "string" ? input : input.toString();
        requestedUrls.push(url);
        if (url.endsWith("/health") || url.endsWith("/ready")) {
          return jsonResponse(buildHealthPayload());
        }
        if (url.includes("/rule-sets?")) {
          if (failList) {
            return jsonResponse(
              { error: { code: "DATABASE_UNAVAILABLE", message: "DB busy", details: null } },
              503
            );
          }
          if (url.includes("offset=20")) {
            return jsonResponse({
              total: 25,
              limit: 20,
              offset: 20,
              rule_sets: [makeSampleRuleSet("page-two-set", { name: "Page Two Set" })],
            });
          }
          return jsonResponse({
            total: 25,
            limit: 20,
            offset: 0,
            rule_sets: [makeSampleRuleSet("page-one-set", { name: "Page One Set" })],
          });
        }
        return jsonResponse({}, 404);
      }),
    });

    render(<App client={client} initialRouteId="rule-sets" pollIntervalMs={null} />);

    // Loading state renders first, then error banner with Retry
    expect(screen.getByLabelText("Loading rule sets")).toBeInTheDocument();
    await waitFor(() => {
      expect(screen.getByText("Failed to load rule sets")).toBeInTheDocument();
    });

    // Retry succeeds and populates page 1 with backend pagination controls
    failList = false;
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    await waitFor(() => {
      expect(screen.getByText("Page One Set")).toBeInTheDocument();
    });
    expect(screen.getByText("v1 Active")).toBeInTheDocument();

    // Paginate via Next -> triggers offset=20
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    await waitFor(() => {
      expect(screen.getByText("Page Two Set")).toBeInTheDocument();
    });
    expect(requestedUrls.some((u) => u.includes("offset=20"))).toBe(true);

    // Verify empty catalog state explicitly
    cleanup();
    const emptyClient = new ApiClient({
      baseUrl: "http://localhost:8000/api/v1",
      fetchImpl: vi.fn(async (input) => {
        const url = typeof input === "string" ? input : input.toString();
        if (url.endsWith("/health") || url.endsWith("/ready")) {
          return jsonResponse(buildHealthPayload());
        }
        return jsonResponse({ total: 0, limit: 20, offset: 0, rule_sets: [] });
      }),
    });
    render(<App client={emptyClient} initialRouteId="rule-sets" pollIntervalMs={null} />);
    await waitFor(() => {
      expect(screen.getByText("No rule sets in catalog")).toBeInTheDocument();
    });
  });

  it("validates create ruleset inputs, prevents duplicate submit, and navigates on creation", async () => {
    let createCalls = 0;
    const deferredCreate: { resolve?: (resp: Response) => void } = {};
    const createdModel = makeSampleRuleSet("winter-sale", {
      name: "Winter Sale",
      active_version: null,
      next_version_number: 1,
    });

    const client = new ApiClient({
      baseUrl: "http://localhost:8000/api/v1",
      fetchImpl: vi.fn((input, init) => {
        const url = typeof input === "string" ? input : input.toString();
        if (url.endsWith("/health") || url.endsWith("/ready")) {
          return Promise.resolve(jsonResponse(buildHealthPayload()));
        }
        if (url.endsWith("/rule-sets") && init?.method === "POST") {
          createCalls += 1;
          return new Promise<Response>((resolve) => {
            deferredCreate.resolve = resolve;
          });
        }
        if (url.endsWith("/rule-sets/winter-sale")) {
          return Promise.resolve(jsonResponse(createdModel));
        }
        if (url.includes("/versions")) {
          return Promise.resolve(
            jsonResponse({
              rule_set_id: createdModel.id,
              rule_set_code: "winter-sale",
              total: 0,
              limit: 10,
              offset: 0,
              versions: [],
            })
          );
        }
        return Promise.resolve(
          jsonResponse({ total: 0, limit: 20, offset: 0, rule_sets: [] })
        );
      }),
    });

    render(<App client={client} initialRouteId="rule-sets" pollIntervalMs={null} />);
    await waitFor(() => {
      expect(screen.getByText("No rule sets in catalog")).toBeInTheDocument();
    });

    fireEvent.click(screen.getAllByRole("button", { name: /Create Rule Set/i })[0]);
    const dialog = screen.getByRole("dialog");

    // Submit empty -> client validation blocks request and displays field errors
    fireEvent.click(within(dialog).getByRole("button", { name: "Create Rule Set" }));
    expect(within(dialog).getByText("Rule-set code is required.")).toBeInTheDocument();
    expect(within(dialog).getByText("Display name is required.")).toBeInTheDocument();
    expect(createCalls).toBe(0);

    // Fill valid fields & submit twice quickly -> only 1 POST issued while button disabled
    fireEvent.change(within(dialog).getByLabelText(/Rule-Set Code/i), {
      target: { value: "winter-sale" },
    });
    fireEvent.change(within(dialog).getByLabelText(/Display Name/i), {
      target: { value: "Winter Sale" },
    });
    fireEvent.change(within(dialog).getByLabelText(/Currency/i), {
      target: { value: "12" },
    });
    fireEvent.click(within(dialog).getByRole("button", { name: "Create Rule Set" }));
    expect(
      within(dialog).getByText("Currency must be a 3-letter ASCII ISO code (e.g. USD, EUR).")
    ).toBeInTheDocument();
    expect(createCalls).toBe(0);

    fireEvent.change(within(dialog).getByLabelText(/Currency/i), {
      target: { value: "usd" },
    });
    const submitBtn = within(dialog).getByRole("button", { name: "Create Rule Set" });
    fireEvent.click(submitBtn);
    await waitFor(() => {
      expect(createCalls).toBe(1);
    });
    const creatingBtn = within(dialog).getByRole("button", { name: "Creating…" });
    expect(creatingBtn).toBeDisabled();
    fireEvent.click(creatingBtn);
    expect(createCalls).toBe(1);

    deferredCreate.resolve?.(jsonResponse(createdModel, 201));

    await waitFor(() => {
      expect(window.location.pathname).toBe("/rule-sets/winter-sale");
    });
    expect(screen.getByText("Draft Editor")).toBeInTheDocument();
  });

  it("renders all 6 discriminated promotion types, saves draft updates, and handles 409 conflicts", async () => {
    const initialModel = makeSampleRuleSet("multi-rules", {
      draft_rules: allSixPromotionRules(),
      draft_revision: 2,
      active_version: null,
      next_version_number: 1,
    });
    let putCalls = 0;
    let simulateConflict = true;

    const client = new ApiClient({
      baseUrl: "http://localhost:8000/api/v1",
      fetchImpl: vi.fn(async (input, init) => {
        const url = typeof input === "string" ? input : input.toString();
        if (url.endsWith("/health") || url.endsWith("/ready")) {
          return jsonResponse(buildHealthPayload());
        }
        if (url.endsWith("/rule-sets/multi-rules")) {
          return jsonResponse(initialModel);
        }
        if (url.endsWith("/rule-sets/multi-rules/draft") && init?.method === "PUT") {
          putCalls += 1;
          if (simulateConflict) {
            return jsonResponse(
              {
                error: {
                  code: "DRAFT_REVISION_CONFLICT",
                  message: "Draft revision mismatch (expected 2)",
                  details: null,
                },
              },
              409
            );
          }
          const body = JSON.parse(String(init.body));
          return jsonResponse({
            ...initialModel,
            name: body.name ?? initialModel.name,
            draft_revision: 3,
            draft_rules: body.draft_rules,
          });
        }
        if (url.includes("/versions")) {
          return jsonResponse({
            rule_set_id: initialModel.id,
            rule_set_code: "multi-rules",
            total: 0,
            limit: 10,
            offset: 0,
            versions: [],
          });
        }
        return jsonResponse({ total: 1, limit: 200, offset: 0, rule_sets: [initialModel] });
      }),
    });

    render(
      <App
        client={client}
        initialRouteId="rule-sets"
        initialRuleSetCode="multi-rules"
        pollIntervalMs={null}
      />
    );

    await waitFor(() => {
      expect(screen.getByTestId("rule-card-5")).toBeInTheDocument();
    });

    // Verify discriminated controls for each of the 6 rule types render cleanly
    expect(
      within(screen.getByTestId("rule-card-0")).getByLabelText(
        /Discount \(percent_bps\)/i
      )
    ).toHaveValue(1500);
    expect(
      within(screen.getByTestId("rule-card-1")).getByLabelText(
        /Discount Amount \(USD minor units\)/i
      )
    ).toHaveValue(500);
    const bxgyCard = screen.getByTestId("rule-card-2");
    expect(within(bxgyCard).getByLabelText(/^Buy Quantity/i)).toHaveValue(2);
    expect(within(bxgyCard).getByLabelText(/^Get Quantity/i)).toHaveValue(1);
    expect(
      within(screen.getByTestId("rule-card-3")).getByLabelText(
        /Bundle Total Price/i
      )
    ).toHaveValue(2500);
    expect(
      within(screen.getByTestId("rule-card-4")).getByLabelText(
        /Minimum Spend Threshold/i
      )
    ).toHaveValue(5000);
    expect(
      within(screen.getByTestId("rule-card-5")).getByLabelText(
        /Qualifying Monthly Visit Number/i
      )
    ).toHaveValue(3);

    // Edit display name -> triggers Save -> 409 conflict surfaced cleanly
    fireEvent.change(screen.getByLabelText(/Workspace Display Name/i), {
      target: { value: "Spring Storewide Edited" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Save Draft" }));

    await waitFor(() => {
      expect(screen.getByText("Draft Revision Conflict (409)")).toBeInTheDocument();
    });
    expect(screen.getByRole("button", { name: "Reload Latest Draft" })).toBeInTheDocument();

    // Retry save cleanly -> succeeds with incremented revision r3
    simulateConflict = false;
    fireEvent.click(screen.getByRole("button", { name: "Save Draft" }));
    await waitFor(() => {
      expect(screen.getByText("Draft saved cleanly as revision r3.")).toBeInTheDocument();
    });
    expect(putCalls).toBe(2);
    expect(screen.getByText("Revision r3")).toBeInTheDocument();
  }, 15000);

  it("displays version history, enforces read-only historical view, and handles publish workflow & 409 conflicts", async () => {
    let publishedCalls = 0;
    const deferredPublish: { resolve?: (resp: Response) => void } = {};
    let publishConflict = false;
    let activeVersionNum = 1;

    const client = new ApiClient({
      baseUrl: "http://localhost:8000/api/v1",
      fetchImpl: vi.fn((input, init) => {
        const url = typeof input === "string" ? input : input.toString();
        if (url.endsWith("/health") || url.endsWith("/ready")) {
          return Promise.resolve(jsonResponse(buildHealthPayload()));
        }
        if (url.endsWith("/rule-sets/pub-demo")) {
          return Promise.resolve(
            jsonResponse(
              makeSampleRuleSet("pub-demo", {
                next_version_number: activeVersionNum + 1,
                active_version: {
                  active_version_id: `ver-${activeVersionNum}`,
                  active_version_number: activeVersionNum,
                  published_at: "2026-12-08T10:00:00Z",
                  published_by: "admin",
                },
                draft_rules: [allSixPromotionRules()[0]],
              })
            )
          );
        }
        if (url.includes("/rule-sets/pub-demo/versions/1")) {
          return Promise.resolve(
            jsonResponse({
              rule_set_id: "11111111-1111-1111-1111-111111111111",
              rule_set_code: "pub-demo",
              version_id: "ver-1",
              version_number: 1,
              currency: "USD",
              content_sha256: "abcdef0123456789abcdef0123456789abcdef0123456789abcdef0123456789",
              rules: [allSixPromotionRules()[0]],
              is_active: activeVersionNum === 1,
              created_by: "admin",
              created_at: "2026-12-08T10:00:00Z",
            })
          );
        }
        if (url.includes("/rule-sets/pub-demo/versions")) {
          const versions =
            activeVersionNum === 2
              ? [
                  {
                    id: "ver-2",
                    rule_set_id: "11111111-1111-1111-1111-111111111111",
                    version_number: 2,
                    currency: "USD",
                    content_sha256: "fedcba9876543210fedcba9876543210fedcba9876543210fedcba9876543210",
                    created_by: "release-bot",
                    created_at: "2026-12-08T11:00:00Z",
                  },
                  {
                    id: "ver-1",
                    rule_set_id: "11111111-1111-1111-1111-111111111111",
                    version_number: 1,
                    currency: "USD",
                    content_sha256: "abcdef0123456789abcdef0123456789abcdef0123456789abcdef0123456789",
                    created_by: "admin",
                    created_at: "2026-12-08T10:00:00Z",
                  },
                ]
              : [
                  {
                    id: "ver-1",
                    rule_set_id: "11111111-1111-1111-1111-111111111111",
                    version_number: 1,
                    currency: "USD",
                    content_sha256: "abcdef0123456789abcdef0123456789abcdef0123456789abcdef0123456789",
                    created_by: "admin",
                    created_at: "2026-12-08T10:00:00Z",
                  },
                ];
          return Promise.resolve(
            jsonResponse({
              rule_set_id: "11111111-1111-1111-1111-111111111111",
              rule_set_code: "pub-demo",
              total: versions.length,
              limit: 10,
              offset: 0,
              versions,
            })
          );
        }
        if (url.endsWith("/rule-sets/pub-demo/publish") && init?.method === "POST") {
          publishedCalls += 1;
          if (publishConflict) {
            return Promise.resolve(
              jsonResponse(
                { error: { code: "CONFLICT", message: "Concurrent publish lock contention", details: null } },
                409
              )
            );
          }
          return new Promise<Response>((resolve) => {
            deferredPublish.resolve = resolve;
          });
        }
        return Promise.resolve(jsonResponse({ total: 1, limit: 200, offset: 0, rule_sets: [] }));
      }),
    });

    render(
      <App
        client={client}
        initialRouteId="rule-sets"
        initialRuleSetCode="pub-demo"
        pollIntervalMs={null}
      />
    );

    await waitFor(() => {
      expect(screen.getByRole("button", { name: "Inspect v1" })).toBeInTheDocument();
    });

    // Open historical v1 inspector -> must be strictly read-only (zero <input> inside dialog)
    fireEvent.click(screen.getByRole("button", { name: "Inspect v1" }));
    const histDialog = await screen.findByRole("dialog");
    expect(within(histDialog).getByText("Read-only snapshot")).toBeInTheDocument();
    await waitFor(() => {
      expect(within(histDialog).getByText(/Snapshot Promotion Rules \(1\)/i)).toBeInTheDocument();
    });
    expect(within(histDialog).queryAllByRole("textbox")).toHaveLength(0);
    expect(within(histDialog).queryByRole("button", { name: /Save/i })).not.toBeInTheDocument();
    fireEvent.click(within(histDialog).getByRole("button", { name: "Close" }));

    // Trigger Publish Draft -> requires explicit confirmation dialog -> prevents duplicate submit
    fireEvent.change(screen.getByLabelText("Published By"), {
      target: { value: "release-bot" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Publish Draft as v2" }));
    const confirmDialog = screen.getByRole("dialog");
    expect(
      within(confirmDialog).getByText(/immutable SHA-256 verified snapshot v2/i)
    ).toBeInTheDocument();

    fireEvent.click(within(confirmDialog).getByRole("button", { name: "Confirm Publish v2" }));
    await waitFor(() => {
      expect(publishedCalls).toBe(1);
    });
    const submittingBtn = within(confirmDialog).getByRole("button", { name: "Submitting…" });
    expect(submittingBtn).toBeDisabled();
    fireEvent.click(submittingBtn);
    expect(publishedCalls).toBe(1);

    activeVersionNum = 2;
    deferredPublish.resolve?.(
      jsonResponse({
        rule_set_id: "11111111-1111-1111-1111-111111111111",
        rule_set_code: "pub-demo",
        version_id: "ver-2",
        version_number: 2,
        currency: "USD",
        content_sha256: "fedcba9876543210fedcba9876543210fedcba9876543210fedcba9876543210",
        published_at: "2026-12-08T11:00:00Z",
        published_by: "release-bot",
      })
    );

    await waitFor(() => {
      expect(screen.getByText("Published v2 as Active Snapshot")).toBeInTheDocument();
    });
    expect(screen.getByRole("button", { name: "Inspect v2" })).toBeInTheDocument();

    // Test publication 409 conflict handling cleanly
    publishConflict = true;
    fireEvent.click(screen.getByRole("button", { name: "Publish Draft as v3" }));
    const conflictDialog = screen.getByRole("dialog");
    fireEvent.click(within(conflictDialog).getByRole("button", { name: "Confirm Publish v3" }));
    await waitFor(() => {
      expect(screen.getByText("Publication Conflict (409)")).toBeInTheDocument();
    });
  });
});
