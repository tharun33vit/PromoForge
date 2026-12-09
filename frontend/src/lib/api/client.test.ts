import { afterEach, describe, expect, it, vi } from "vitest";
import {
  ApiClient,
  ApiError,
  DEFAULT_API_BASE_URL,
  getApiBaseUrl,
  isApiError,
  normalizeBaseUrl,
} from "./index";

function jsonResponse(body: unknown, status: number = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

describe("API config and client", () => {
  afterEach(() => {
    vi.useRealTimers();
  });

  it("normalizes base URLs and uses default local API base URL", () => {
    expect(normalizeBaseUrl(undefined)).toBe(DEFAULT_API_BASE_URL);
    expect(normalizeBaseUrl("  ")).toBe(DEFAULT_API_BASE_URL);
    expect(normalizeBaseUrl("https://promo.example.com/api/v1///")).toBe(
      "https://promo.example.com/api/v1"
    );
    expect(getApiBaseUrl().length).toBeGreaterThan(0);
  });

  it("handles GET, POST, and PUT requests with JSON payloads and query params", async () => {
    const calls: Array<{ url: string; method: string; body: string | null }> =
      [];

    const fetchMock: typeof fetch = vi.fn(async (input, init) => {
      const url = typeof input === "string" ? input : input.toString();
      calls.push({
        url,
        method: init?.method ?? "GET",
        body: typeof init?.body === "string" ? init.body : null,
      });

      if (url.endsWith("/health")) {
        return jsonResponse({
          status: "ok",
          service: "PromoForge",
          environment: "test",
          database: "ok",
          sweeper_enabled: false,
          sweeper_running: false,
          cached_rule_sets: 2,
        });
      }

      if (url.includes("/rule-sets?") && init?.method === "GET") {
        return jsonResponse({
          total: 1,
          limit: 10,
          offset: 0,
          rule_sets: [],
        });
      }

      if (url.endsWith("/rule-sets") && init?.method === "POST") {
        return jsonResponse(
          {
            id: "rs-1",
            code: "default",
            name: "Default",
            currency: "USD",
            draft_revision: 1,
            next_version_number: 1,
            draft_rules: [],
            active_version: null,
            created_at: "2026-12-08T10:00:00Z",
            updated_at: "2026-12-08T10:00:00Z",
          },
          201
        );
      }

      return jsonResponse({
        id: "rs-1",
        code: "default",
        name: "Default Updated",
        currency: "USD",
        draft_revision: 2,
        next_version_number: 1,
        draft_rules: [],
        active_version: null,
        created_at: "2026-12-08T10:00:00Z",
        updated_at: "2026-12-08T10:01:00Z",
      });
    });

    const client = new ApiClient({
      baseUrl: "http://localhost:8000/api/v1/",
      fetchImpl: fetchMock,
    });

    const health = await client.getHealth();
    expect(health.cached_rule_sets).toBe(2);

    const list = await client.listRuleSets({ limit: 10, offset: 0 });
    expect(list.total).toBe(1);
    expect(calls[1].url).toBe(
      "http://localhost:8000/api/v1/rule-sets?limit=10&offset=0"
    );

    const created = await client.createRuleSet({
      code: "default",
      name: "Default",
      currency: "USD",
      draft_rules: [],
    });
    expect(created.draft_revision).toBe(1);
    expect(calls[2].method).toBe("POST");

    const updated = await client.updateRuleSetDraft("default", {
      expected_revision: 1,
      draft_rules: [],
      name: "Default Updated",
    });
    expect(updated.draft_revision).toBe(2);
    expect(calls[3].method).toBe("PUT");
  });

  it("maps structured 422, 404, 409, and 503 responses into ApiError", async () => {
    const cases: Array<{
      status: number;
      code: string;
      kind: ApiError["kind"];
      message: string;
    }> = [
      {
        status: 422,
        code: "VALIDATION_ERROR",
        kind: "VALIDATION_ERROR",
        message: "Request validation failed.",
      },
      {
        status: 404,
        code: "NOT_FOUND",
        kind: "NOT_FOUND",
        message: "RuleSet code='missing' not found",
      },
      {
        status: 409,
        code: "DRAFT_REVISION_CONFLICT",
        kind: "CONFLICT",
        message: "Draft revision mismatch",
      },
      {
        status: 503,
        code: "DATABASE_UNAVAILABLE",
        kind: "SERVICE_UNAVAILABLE",
        message: "Database dependency is unavailable.",
      },
    ];

    for (const c of cases) {
      const client = new ApiClient({
        baseUrl: "http://localhost:8000/api/v1",
        fetchImpl: vi.fn(async () =>
          jsonResponse(
            { error: { code: c.code, message: c.message, details: null } },
            c.status
          )
        ),
      });

      try {
        await client.getRuleSet("missing");
        expect.unreachable(`Expected error for status ${c.status}`);
      } catch (err) {
        expect(isApiError(err)).toBe(true);
        if (isApiError(err)) {
          expect(err.status).toBe(c.status);
          expect(err.code).toBe(c.code);
          expect(err.kind).toBe(c.kind);
          expect(err.message).toBe(c.message);
        }
      }
    }
  });

  it("preserves HealthResponse payload when /ready returns 503", async () => {
    const client = new ApiClient({
      baseUrl: "http://localhost:8000/api/v1",
      fetchImpl: vi.fn(async () =>
        jsonResponse(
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
        )
      ),
    });

    try {
      await client.getReady();
      expect.unreachable("Expected 503 ApiError");
    } catch (err) {
      expect(isApiError(err)).toBe(true);
      if (isApiError(err)) {
        expect(err.status).toBe(503);
        expect(err.code).toBe("READINESS_UNAVAILABLE");
        expect(err.kind).toBe("SERVICE_UNAVAILABLE");
      }
    }
  });

  it("maps network failures and request timeouts to structured ApiErrors", async () => {
    const networkClient = new ApiClient({
      baseUrl: "http://localhost:8000/api/v1",
      fetchImpl: vi.fn(async () => {
        throw new TypeError("Failed to fetch");
      }),
    });

    await expect(networkClient.getHealth()).rejects.toMatchObject({
      code: "NETWORK_ERROR",
      kind: "NETWORK_ERROR",
      status: null,
    });

    vi.useFakeTimers();
    const timeoutClient = new ApiClient({
      baseUrl: "http://localhost:8000/api/v1",
      timeoutMs: 25,
      fetchImpl: vi.fn(
        (_input, init) =>
          new Promise<Response>((_resolve, reject) => {
            init?.signal?.addEventListener("abort", () => {
              reject(new DOMException("Aborted", "AbortError"));
            });
          })
      ),
    });

    const pending = timeoutClient.getHealth();
    const assertion = expect(pending).rejects.toMatchObject({
      code: "TIMEOUT_ERROR",
      kind: "TIMEOUT_ERROR",
      status: null,
    });
    await vi.advanceTimersByTimeAsync(30);
    await assertion;
  });
});
