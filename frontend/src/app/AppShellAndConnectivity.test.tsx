import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import App from "./App";
import { ApiClient } from "../lib/api";

function jsonResponse(body: unknown, status: number = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function createHealthyClient() {
  return new ApiClient({
    baseUrl: "http://localhost:8000/api/v1",
    fetchImpl: vi.fn(async (input) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.endsWith("/health") || url.endsWith("/ready")) {
        return jsonResponse({
          status: "ok",
          service: "PromoForge",
          environment: "development",
          database: "ok",
          sweeper_enabled: true,
          sweeper_running: true,
          cached_rule_sets: 3,
        });
      }
      if (url.includes("/rule-sets")) {
        return jsonResponse({
          total: 2,
          limit: 200,
          offset: 0,
          rule_sets: [
            {
              id: "11111111-1111-1111-1111-111111111111",
              code: "default",
              name: "Spring Storewide",
              currency: "USD",
              draft_revision: 3,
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
            },
            {
              id: "33333333-3333-3333-3333-333333333333",
              code: "vip-draft",
              name: "VIP Draft Workspace",
              currency: "USD",
              draft_revision: 1,
              next_version_number: 1,
              draft_rules: [],
              active_version: null,
              created_at: "2026-12-08T09:30:00Z",
              updated_at: "2026-12-08T09:30:00Z",
            },
          ],
        });
      }
      return jsonResponse({}, 404);
    }),
  });
}

describe("PromoForge application shell, navigation, and connectivity", () => {
  beforeEach(() => {
    window.history.replaceState({}, "", "/");
  });

  afterEach(() => {
    window.history.replaceState({}, "", "/");
  });

  it("renders sidebar navigation, real overview data, and transitions across sections", async () => {
    const client = createHealthyClient();
    render(<App client={client} pollIntervalMs={null} />);

    expect(screen.getByText("PromoForge")).toBeInTheDocument();
    expect(screen.getByRole("heading", { level: 1, name: "Overview" })).toBeInTheDocument();

    // Real rule-set metrics & connectivity pill appear cleanly
    await waitFor(() => {
      expect(screen.getByText("API & DB Ready")).toBeInTheDocument();
    });
    expect(screen.getByText("Spring Storewide")).toBeInTheDocument();
    expect(screen.getByText("1 draft-only (unpublished)")).toBeInTheDocument();
    expect(screen.getByText("No global quote feed endpoint")).toBeInTheDocument();

    // Navigate to Rule Sets via sidebar link
    const ruleSetsNav = screen.getByRole("link", { name: "Rule Sets" });
    fireEvent.click(ruleSetsNav);
    expect(
      screen.getByRole("heading", { level: 1, name: "Rule Sets" })
    ).toBeInTheDocument();
    expect(ruleSetsNav).toHaveAttribute("aria-current", "page");
    expect(window.location.pathname).toBe("/rule-sets");

    // Navigate to Pricing Simulator and Redemptions
    fireEvent.click(screen.getByRole("link", { name: "Pricing Simulator" }));
    expect(
      screen.getByRole("heading", { level: 1, name: "Pricing Simulator" })
    ).toBeInTheDocument();

    fireEvent.click(screen.getByRole("link", { name: "Redemptions" }));
    expect(
      screen.getByRole("heading", { level: 1, name: "Redemptions" })
    ).toBeInTheDocument();

    // Navigate to API / System Status
    fireEvent.click(screen.getByRole("link", { name: "API / System Status" }));
    expect(
      screen.getByRole("heading", { level: 1, name: "API / System Status" })
    ).toBeInTheDocument();
    expect(screen.getByText("Alive (200 OK)")).toBeInTheDocument();
    expect(screen.getByText("Ready (200 OK)")).toBeInTheDocument();
  });

  it("distinguishes live backend from unavailable database (503)", async () => {
    const degradedClient = new ApiClient({
      baseUrl: "http://localhost:8000/api/v1",
      fetchImpl: vi.fn(async (input) => {
        const url = typeof input === "string" ? input : input.toString();
        if (url.endsWith("/health")) {
          return jsonResponse({
            status: "ok",
            service: "PromoForge",
            environment: "development",
            database: "unavailable",
            sweeper_enabled: true,
            sweeper_running: false,
            cached_rule_sets: 0,
          });
        }
        if (url.endsWith("/ready")) {
          return jsonResponse(
            {
              status: "unavailable",
              service: "PromoForge",
              environment: "development",
              database: "unavailable",
              sweeper_enabled: true,
              sweeper_running: false,
              cached_rule_sets: 0,
            },
            503
          );
        }
        return jsonResponse(
          {
            error: {
              code: "DATABASE_UNAVAILABLE",
              message: "Database dependency is unavailable.",
              details: null,
            },
          },
          503
        );
      }),
    });

    render(
      <App
        client={degradedClient}
        initialRouteId="system-status"
        pollIntervalMs={null}
      />
    );

    await waitFor(() => {
      expect(screen.getByText("API Alive · DB Unavailable")).toBeInTheDocument();
    });
    expect(screen.getByText("Alive (200 OK)")).toBeInTheDocument();
    expect(screen.getByText("Unavailable (503)")).toBeInTheDocument();
    expect(
      screen.getByText("Degraded Mode: Application Alive, PostgreSQL Unavailable")
    ).toBeInTheDocument();
  });

  it("shows honest unavailable status when backend is unreachable and supports responsive drawer toggle", async () => {
    const offlineClient = new ApiClient({
      baseUrl: "http://localhost:8000/api/v1",
      fetchImpl: vi.fn(async () => {
        throw new TypeError("Failed to fetch");
      }),
    });

    render(<App client={offlineClient} pollIntervalMs={null} />);

    await waitFor(() => {
      expect(screen.getByText("Backend Unreachable")).toBeInTheDocument();
    });
    expect(screen.getByText("PromoForge API unreachable")).toBeInTheDocument();

    const sidebar = screen.getByLabelText("Primary sidebar");
    expect(sidebar.className).toContain("-translate-x-full");

    fireEvent.click(screen.getByRole("button", { name: "Open navigation menu" }));
    expect(sidebar.className).toContain("translate-x-0");

    fireEvent.click(screen.getByRole("button", { name: "Close navigation menu" }));
    expect(sidebar.className).toContain("-translate-x-full");
  });

  it("renders honest empty state when zero rule sets exist in PostgreSQL", async () => {
    const emptyClient = new ApiClient({
      baseUrl: "http://localhost:8000/api/v1",
      fetchImpl: vi.fn(async (input) => {
        const url = typeof input === "string" ? input : input.toString();
        if (url.endsWith("/health") || url.endsWith("/ready")) {
          return jsonResponse({
            status: "ok",
            service: "PromoForge",
            environment: "development",
            database: "ok",
            sweeper_enabled: false,
            sweeper_running: false,
            cached_rule_sets: 0,
          });
        }
        return jsonResponse({
          total: 0,
          limit: 200,
          offset: 0,
          rule_sets: [],
        });
      }),
    });

    render(<App client={emptyClient} pollIntervalMs={null} />);

    await waitFor(() => {
      expect(screen.getByText("No rule sets configured yet")).toBeInTheDocument();
    });
    expect(screen.getByText("0 draft-only (unpublished)")).toBeInTheDocument();
  });

  it("supports direct deep-links, /rulesets alias, browser popstate history, and unknown route recovery", async () => {
    const client = createHealthyClient();

    // 1. /rulesets alias resolves to Rule Sets
    window.history.replaceState({}, "", "/rulesets");
    render(<App client={client} pollIntervalMs={null} />);
    expect(
      screen.getByRole("heading", { level: 1, name: "Rule Sets" })
    ).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Rule Sets" })).toHaveAttribute(
      "aria-current",
      "page"
    );

    // 2. Simulate browser popstate to /pricing and then unknown route /unknown-page
    window.history.replaceState({}, "", "/pricing");
    fireEvent(window, new PopStateEvent("popstate"));
    expect(
      screen.getByRole("heading", { level: 1, name: "Pricing Simulator" })
    ).toBeInTheDocument();

    window.history.replaceState({}, "", "/unknown-page");
    fireEvent(window, new PopStateEvent("popstate"));
    expect(
      screen.getByRole("heading", { level: 1, name: "Page Not Found" })
    ).toBeInTheDocument();
    expect(
      screen.getByText(/\/unknown-page/i)
    ).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Overview" })).not.toHaveAttribute(
      "aria-current",
      "page"
    );

    // Recovery CTA returns to Overview cleanly
    fireEvent.click(
      screen.getByRole("button", { name: "Return to Overview" })
    );
    expect(
      screen.getByRole("heading", { level: 1, name: "Overview" })
    ).toBeInTheDocument();
    expect(window.location.pathname).toBe("/");

    // 3. Direct /rule-sets/default deep link mounts RuleSetDetailPage cleanly
    cleanup();
    window.history.replaceState({}, "", "/rule-sets/default");
    const detailClient = new ApiClient({
      baseUrl: "http://localhost:8000/api/v1",
      fetchImpl: vi.fn(async (input) => {
        const url = typeof input === "string" ? input : input.toString();
        if (url.endsWith("/health") || url.endsWith("/ready")) {
          return jsonResponse({
            status: "ok",
            service: "PromoForge",
            environment: "development",
            database: "ok",
            sweeper_enabled: false,
            sweeper_running: false,
            cached_rule_sets: 1,
          });
        }
        if (url.endsWith("/rule-sets/default")) {
          return jsonResponse({
            id: "11111111-1111-1111-1111-111111111111",
            code: "default",
            name: "Spring Storewide",
            currency: "USD",
            draft_revision: 1,
            next_version_number: 2,
            draft_rules: [],
            active_version: null,
            created_at: "2026-12-08T09:00:00Z",
            updated_at: "2026-12-08T09:00:00Z",
          });
        }
        if (url.includes("/versions")) {
          return jsonResponse({
            rule_set_id: "11111111-1111-1111-1111-111111111111",
            rule_set_code: "default",
            total: 0,
            limit: 10,
            offset: 0,
            versions: [],
          });
        }
        return jsonResponse({ total: 0, limit: 200, offset: 0, rule_sets: [] });
      }),
    });
    render(<App client={detailClient} pollIntervalMs={null} />);
    await waitFor(() => {
      expect(screen.getByText("Draft Editor")).toBeInTheDocument();
    });
  });
});
