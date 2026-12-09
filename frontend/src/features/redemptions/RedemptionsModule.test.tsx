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
import type { RedemptionResponse, RedemptionStatus } from "../../types/api";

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
    sweeper_enabled: true,
    sweeper_running: true,
    cached_rule_sets: 1,
  };
}

function buildRuleSetsList() {
  return {
    total: 1,
    limit: 200,
    offset: 0,
    rule_sets: [
      {
        id: "rs-111",
        code: "default",
        name: "Default Storefront",
        currency: "USD",
        draft_revision: 1,
        next_version_number: 2,
        draft_rules: [],
        active_version: {
          active_version_id: "ver-111",
          active_version_number: 1,
          published_at: "2026-12-08T10:00:00Z",
          published_by: "admin",
        },
        created_at: "2026-12-08T09:00:00Z",
        updated_at: "2026-12-08T10:00:00Z",
      },
    ],
  };
}

const REDEMPTION_ID_1 = "11111111-1111-4111-8111-111111111111";
const REDEMPTION_ID_2 = "22222222-2222-4222-8222-222222222222";
const MISSING_ID = "99999999-9999-4999-8999-999999999999";

function makeRedemption(
  id: string,
  status: RedemptionStatus,
  overrides: Partial<RedemptionResponse> = {}
): RedemptionResponse {
  return {
    redemption_id: id,
    rule_set_id: "rs-111",
    rule_set_version_id: "ver-111",
    quote_id: null,
    customer_id: "cust-vip",
    rule_id: "PROMO30",
    branch_id: null,
    order_id: status === "CONFIRMED" ? "ORD-777" : null,
    status,
    ttl_seconds: 900,
    window_days: 30,
    reserved_at: "2026-12-08T12:00:00Z",
    expires_at: "2026-12-08T12:15:00Z",
    effective_from:
      status === "CONFIRMED"
        ? "2026-12-08T12:02:00Z"
        : "2026-12-08T12:00:00Z",
    active_until: "2027-01-07T12:00:00Z",
    confirmed_at: status === "CONFIRMED" ? "2026-12-08T12:02:00Z" : null,
    released_at: status === "RELEASED" ? "2026-12-08T12:03:00Z" : null,
    ...overrides,
  };
}

describe("Phase 6E Redemption Management Module", () => {
  beforeEach(() => {
    window.history.replaceState({}, "", "/");
  });

  afterEach(() => {
    cleanup();
    window.history.replaceState({}, "", "/");
  });

  it("handles eligibility success, rejection, API errors, and reservation creation with duplicate-submit guard and 409 conflicts", async () => {
    let reserveCalls = 0;
    const deferredReserve: { resolve?: (resp: Response) => void } = {};
    let conflictOnReserve = false;

    const client = new ApiClient({
      baseUrl: "http://localhost:8000/api/v1",
      fetchImpl: vi.fn((input, init) => {
        const url = typeof input === "string" ? input : input.toString();
        if (url.endsWith("/health") || url.endsWith("/ready")) {
          return Promise.resolve(jsonResponse(buildHealthPayload()));
        }
        if (url.includes("/rule-sets?")) {
          return Promise.resolve(jsonResponse(buildRuleSetsList()));
        }
        if (url.includes("/redemptions/eligibility")) {
          if (url.includes("customer_id=cust-bad-rule")) {
            return Promise.resolve(
              jsonResponse(
                {
                  error: {
                    code: "NOT_FOUND",
                    message: "Rule 'MISSING_RULE' not found",
                    details: null,
                  },
                },
                404
              )
            );
          }
          if (url.includes("customer_id=cust-blocked")) {
            return Promise.resolve(
              jsonResponse({
                rule_set_id: "rs-111",
                rule_set_code: "default",
                customer_id: "cust-blocked",
                rule_id: "PROMO30",
                eligible: false,
                active_redeemed_rule_ids: ["PROMO30"],
              })
            );
          }
          return Promise.resolve(
            jsonResponse({
              rule_set_id: "rs-111",
              rule_set_code: "default",
              customer_id: "cust-vip",
              rule_id: "PROMO30",
              eligible: true,
              active_redeemed_rule_ids: [],
            })
          );
        }
        if (url.endsWith("/redemptions/reserve") && init?.method === "POST") {
          reserveCalls += 1;
          if (conflictOnReserve) {
            return Promise.resolve(
              jsonResponse(
                {
                  error: {
                    code: "ALREADY_REDEEMED_30D",
                    message:
                      "Promotion 'PROMO30' already reserved or redeemed within 30d window",
                    details: null,
                  },
                },
                409
              )
            );
          }
          return new Promise<Response>((resolve) => {
            deferredReserve.resolve = resolve;
          });
        }
        return Promise.resolve(jsonResponse({}, 404));
      }),
    });

    render(
      <App client={client} initialRouteId="redemptions" pollIntervalMs={null} />
    );

    // Wait for rule-set options & empty initial lookup state
    await waitFor(() => {
      expect(screen.getByText("No redemption selected")).toBeInTheDocument();
    });
    expect(
      screen.getByText(/Eligibility Check → Reserve → Confirm \/ Release/i)
    ).toBeInTheDocument();

    // 1. Eligibility eligible = true
    fireEvent.change(
      screen.getAllByLabelText(/Customer ID/i)[0],
      { target: { value: "cust-vip" } }
    );
    fireEvent.change(screen.getByLabelText(/Rule ID \(optional\)/i), {
      target: { value: "PROMO30" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Check Eligibility" }));
    const eligBox1 = await screen.findByTestId("eligibility-result-box");
    expect(within(eligBox1).getByText("Eligible")).toBeInTheDocument();

    // 2. Eligibility eligible = false (active lock)
    fireEvent.change(screen.getAllByLabelText(/Customer ID/i)[0], {
      target: { value: "cust-blocked" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Check Eligibility" }));
    await waitFor(() => {
      expect(
        screen.getByText("Ineligible (Active 30-Day Lock)")
      ).toBeInTheDocument();
    });

    // 3. Eligibility 404 NOT_FOUND never shown as eligible
    fireEvent.change(screen.getAllByLabelText(/Customer ID/i)[0], {
      target: { value: "cust-bad-rule" } },
    );
    fireEvent.click(screen.getByRole("button", { name: "Check Eligibility" }));
    await waitFor(() => {
      expect(screen.getByText("Resource Not Found (404)")).toBeInTheDocument();
    });
    expect(screen.queryByTestId("eligibility-result-box")).not.toBeInTheDocument();

    // 4 & 5. Reserve redemption + duplicate submission guard
    fireEvent.change(screen.getAllByLabelText(/Customer ID/i)[1], {
      target: { value: "cust-vip" } },
    );
    fireEvent.change(screen.getByLabelText(/^Rule ID\s*\*?$/i), {
      target: { value: "PROMO30" },
    });
    const reserveBtn = screen.getByRole("button", {
      name: "Reserve Redemption Hold",
    });
    fireEvent.click(reserveBtn);
    await waitFor(() => {
      expect(reserveCalls).toBe(1);
    });
    const reservingBtn = screen.getByRole("button", { name: "Reserving Hold…" });
    expect(reservingBtn).toBeDisabled();
    fireEvent.click(reservingBtn);
    expect(reserveCalls).toBe(1);

    deferredReserve.resolve?.(
      jsonResponse(makeRedemption(REDEMPTION_ID_1, "RESERVED"), 201)
    );

    const createdBox = await screen.findByTestId("created-reservation-box");
    expect(within(createdBox).getByText("RESERVED")).toBeInTheDocument();
    expect(within(createdBox).getByText(REDEMPTION_ID_1)).toBeInTheDocument();

    // Inspect Created Hold loads details panel cleanly in RESERVED state
    fireEvent.click(
      within(createdBox).getByRole("button", { name: /Inspect Created Hold/i })
    );
    const detailsPanel = screen.getByTestId("redemption-details-panel");
    expect(within(detailsPanel).getByText("RESERVED")).toBeInTheDocument();

    // 6. Reserve conflict (409 ALREADY_REDEEMED_30D)
    conflictOnReserve = true;
    fireEvent.click(
      screen.getByRole("button", { name: "Reserve Redemption Hold" })
    );
    await waitFor(() => {
      expect(
        screen.getByText("30-Day Claim Conflict (409 ALREADY_REDEEMED_30D)")
      ).toBeInTheDocument();
    });
  }, 15000);

  it("handles lookup, confirm/release confirmation dialogs, cancellation, expiry 409 recovery, and terminal state guards", async () => {
    let stateById: Record<string, RedemptionResponse> = {
      [REDEMPTION_ID_1]: makeRedemption(REDEMPTION_ID_1, "RESERVED"),
      [REDEMPTION_ID_2]: makeRedemption(REDEMPTION_ID_2, "RESERVED"),
    };
    let confirmMode: "ok" | "expired" | "invalid_state" = "ok";
    let confirmCalls = 0;
    let releaseCalls = 0;
    const deferredGet: { resolve?: (resp: Response) => void } = {};
    let holdNextGet = false;

    const client = new ApiClient({
      baseUrl: "http://localhost:8000/api/v1",
      fetchImpl: vi.fn((input, init) => {
        const url = typeof input === "string" ? input : input.toString();
        if (url.endsWith("/health") || url.endsWith("/ready")) {
          return Promise.resolve(jsonResponse(buildHealthPayload()));
        }
        if (url.includes("/rule-sets?")) {
          return Promise.resolve(jsonResponse(buildRuleSetsList()));
        }
        if (url.endsWith(`/redemptions/${MISSING_ID}`)) {
          return Promise.resolve(
            jsonResponse(
              {
                error: {
                  code: "NOT_FOUND",
                  message: `PromotionRedemption ${MISSING_ID} not found`,
                  details: null,
                },
              },
              404
            )
          );
        }
        if (url.endsWith(`/redemptions/${REDEMPTION_ID_1}`) && init?.method === "GET") {
          if (holdNextGet) {
            holdNextGet = false;
            return new Promise<Response>((resolve) => {
              deferredGet.resolve = resolve;
            });
          }
          return Promise.resolve(jsonResponse(stateById[REDEMPTION_ID_1]));
        }
        if (url.endsWith(`/redemptions/${REDEMPTION_ID_2}`) && init?.method === "GET") {
          return Promise.resolve(jsonResponse(stateById[REDEMPTION_ID_2]));
        }
        if (url.endsWith("/confirm") && init?.method === "POST") {
          confirmCalls += 1;
          const id = url.includes(REDEMPTION_ID_1)
            ? REDEMPTION_ID_1
            : REDEMPTION_ID_2;
          if (confirmMode === "expired") {
            stateById[id] = makeRedemption(id, "EXPIRED");
            return Promise.resolve(
              jsonResponse(
                {
                  error: {
                    code: "RESERVATION_EXPIRED",
                    message: "409 ReservationExpired",
                    details: null,
                  },
                },
                409
              )
            );
          }
          if (confirmMode === "invalid_state") {
            return Promise.resolve(
              jsonResponse(
                {
                  error: {
                    code: "INVALID_RESERVATION_STATE",
                    message: `Reservation ${id} cannot be confirmed from state RELEASED`,
                    details: null,
                  },
                },
                409
              )
            );
          }
          const body = JSON.parse(String(init.body || "{}"));
          stateById[id] = makeRedemption(id, "CONFIRMED", {
            order_id: body.order_id ?? null,
          });
          return Promise.resolve(jsonResponse(stateById[id]));
        }
        if (url.endsWith("/release") && init?.method === "POST") {
          releaseCalls += 1;
          stateById[REDEMPTION_ID_2] = makeRedemption(REDEMPTION_ID_2, "RELEASED");
          return Promise.resolve(jsonResponse(stateById[REDEMPTION_ID_2]));
        }
        return Promise.resolve(jsonResponse({}, 404));
      }),
    });

    render(
      <App client={client} initialRouteId="redemptions" pollIntervalMs={null} />
    );

    const lookupInput = screen.getByLabelText("Redemption ID (UUID)");

    // 8. Not found lookup
    fireEvent.change(lookupInput, { target: { value: MISSING_ID } });
    fireEvent.click(
      screen.getByRole("button", { name: "Retrieve Redemption" })
    );
    await waitFor(() => {
      expect(screen.getByText("Resource Not Found (404)")).toBeInTheDocument();
    });

    // 7 & 14. Loading state then lookup success
    holdNextGet = true;
    fireEvent.change(lookupInput, { target: { value: REDEMPTION_ID_1 } });
    fireEvent.click(
      screen.getByRole("button", { name: "Retrieve Redemption" })
    );
    expect(
      screen.getByText("Loading redemption record from PostgreSQL…")
    ).toBeInTheDocument();
    deferredGet.resolve?.(jsonResponse(stateById[REDEMPTION_ID_1]));

    const details1 = await screen.findByTestId("redemption-details-panel");
    expect(within(details1).getByText("RESERVED")).toBeInTheDocument();

    // 13. Dialog cancellation sends zero mutations
    fireEvent.click(
      within(details1).getByRole("button", { name: "Confirm Reservation" })
    );
    const cancelDialog = screen.getByRole("dialog");
    fireEvent.click(within(cancelDialog).getByRole("button", { name: "Cancel" }));
    expect(confirmCalls).toBe(0);
    expect(within(details1).getByText("RESERVED")).toBeInTheDocument();

    // 9. Confirm with order_id -> transitions to CONFIRMED and hides Confirm/Release actions
    fireEvent.change(within(details1).getByLabelText(/Order ID to bind/i), {
      target: { value: "ORD-9001" },
    });
    fireEvent.click(
      within(details1).getByRole("button", { name: "Confirm Reservation" })
    );
    const confirmDialog = screen.getByRole("dialog");
    fireEvent.click(
      within(confirmDialog).getByRole("button", { name: "Confirm Redemption" })
    );
    await waitFor(() => {
      expect(
        screen.getByText("Reservation confirmed (status: CONFIRMED).")
      ).toBeInTheDocument();
    });
    expect(within(details1).getByText("ORD-9001")).toBeInTheDocument();
    expect(within(details1).getByText("Terminal State")).toBeInTheDocument();
    expect(
      within(details1).getByText(/No confirm or release actions are available/i)
    ).toBeInTheDocument();
    expect(
      within(details1).queryByRole("button", { name: "Confirm Reservation" })
    ).not.toBeInTheDocument();
    expect(
      within(details1).queryByRole("button", { name: "Release Hold" })
    ).not.toBeInTheDocument();

    // 10. Release flow on REDEMPTION_ID_2 -> RELEASED terminal state
    fireEvent.change(lookupInput, { target: { value: REDEMPTION_ID_2 } });
    fireEvent.click(
      screen.getByRole("button", { name: "Retrieve Redemption" })
    );
    await waitFor(() => {
      expect(
        within(screen.getByTestId("redemption-details-panel")).getByText(
          REDEMPTION_ID_2
        )
      ).toBeInTheDocument();
    });
    const details2 = screen.getByTestId("redemption-details-panel");
    fireEvent.click(
      within(details2).getByRole("button", { name: "Release Hold" })
    );
    const releaseDialog = screen.getByRole("dialog");
    fireEvent.click(
      within(releaseDialog).getByRole("button", { name: "Confirm Release" })
    );
    await waitFor(() => {
      expect(
        screen.getByText("Reservation released (status: RELEASED).")
      ).toBeInTheDocument();
    });
    expect(releaseCalls).toBe(1);
    expect(
      within(details2).queryByRole("button", { name: "Confirm Reservation" })
    ).not.toBeInTheDocument();

    // 11 & 12. Expired reservation (409 RESERVATION_EXPIRED -> refreshes authoritative EXPIRED state)
    stateById[REDEMPTION_ID_1] = makeRedemption(REDEMPTION_ID_1, "RESERVED");
    confirmMode = "expired";
    fireEvent.change(lookupInput, { target: { value: REDEMPTION_ID_1 } });
    fireEvent.click(
      screen.getByRole("button", { name: "Retrieve Redemption" })
    );
    await waitFor(() => {
      expect(
        within(screen.getByTestId("redemption-details-panel")).getByText(
          "RESERVED"
        )
      ).toBeInTheDocument();
    });
    fireEvent.click(
      within(screen.getByTestId("redemption-details-panel")).getByRole(
        "button",
        { name: "Confirm Reservation" }
      )
    );
    fireEvent.click(
      within(screen.getByRole("dialog")).getByRole("button", {
        name: "Confirm Redemption",
      })
    );
    await waitFor(() => {
      expect(
        screen.getByText("Reservation Expired (409 RESERVATION_EXPIRED)")
      ).toBeInTheDocument();
    });
    await waitFor(() => {
      expect(
        within(screen.getByTestId("redemption-details-panel")).getAllByText(
          "EXPIRED"
        )
      ).toHaveLength(2);
    });
    expect(
      within(screen.getByTestId("redemption-details-panel")).queryByRole(
        "button",
        { name: "Confirm Reservation" }
      )
    ).not.toBeInTheDocument();

    // 12. Invalid state transition (409 INVALID_RESERVATION_STATE)
    stateById[REDEMPTION_ID_1] = makeRedemption(REDEMPTION_ID_1, "RESERVED");
    confirmMode = "invalid_state";
    fireEvent.click(screen.getByRole("button", { name: "Refresh Details" }));
    await waitFor(() => {
      expect(
        within(screen.getByTestId("redemption-details-panel")).getByText(
          "RESERVED"
        )
      ).toBeInTheDocument();
    });
    fireEvent.click(
      within(screen.getByTestId("redemption-details-panel")).getByRole(
        "button",
        { name: "Confirm Reservation" }
      )
    );
    fireEvent.click(
      within(screen.getByRole("dialog")).getByRole("button", {
        name: "Confirm Redemption",
      })
    );
    await waitFor(() => {
      expect(
        screen.getByText("Invalid State Transition (409 INVALID_RESERVATION_STATE)")
      ).toBeInTheDocument();
    });
  }, 15000);
});
