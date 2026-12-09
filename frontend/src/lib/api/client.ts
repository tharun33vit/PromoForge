import type {
  HealthResponse,
  PersistedQuoteResponse,
  PricingQuoteRequest,
  PricingQuoteResponse,
  QuoteReplayResponse,
  RedemptionConfirmRequest,
  RedemptionEligibilityResponse,
  RedemptionReserveRequest,
  RedemptionResponse,
  RuleSetCreateRequest,
  RuleSetDetailResponse,
  RuleSetDraftUpdateRequest,
  RuleSetListResponse,
  RuleSetPublishRequest,
  RuleSetPublishResponse,
  RuleSetVersionDetailResponse,
  RuleSetVersionHistoryResponse,
} from "../../types/api";
import { DEFAULT_REQUEST_TIMEOUT_MS, getApiBaseUrl, normalizeBaseUrl } from "./config";
import { ApiError, buildHttpApiError } from "./errors";

export interface RequestOptions {
  signal?: AbortSignal;
  timeoutMs?: number;
  query?: Record<string, string | number | boolean | null | undefined>;
}

export interface ApiClientConfig {
  baseUrl?: string;
  timeoutMs?: number;
  fetchImpl?: typeof fetch;
}

function buildQueryString(
  query: Record<string, string | number | boolean | null | undefined> | undefined
): string {
  if (!query) {
    return "";
  }
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(query)) {
    if (value !== undefined && value !== null) {
      params.set(key, String(value));
    }
  }
  const encoded = params.toString();
  return encoded ? `?${encoded}` : "";
}

export class ApiClient {
  readonly baseUrl: string;
  private readonly defaultTimeoutMs: number;
  private readonly fetchImpl: typeof fetch;

  constructor(config: ApiClientConfig = {}) {
    this.baseUrl =
      config.baseUrl !== undefined
        ? normalizeBaseUrl(config.baseUrl)
        : getApiBaseUrl();
    this.defaultTimeoutMs = config.timeoutMs ?? DEFAULT_REQUEST_TIMEOUT_MS;
    this.fetchImpl =
      config.fetchImpl ?? ((input, init) => globalThis.fetch(input, init));
  }

  private buildUrl(
    path: string,
    query?: Record<string, string | number | boolean | null | undefined>
  ): string {
    const normalizedPath = path.startsWith("/") ? path : `/${path}`;
    return `${this.baseUrl}${normalizedPath}${buildQueryString(query)}`;
  }

  async request<T>(
    method: "GET" | "POST" | "PUT",
    path: string,
    body?: unknown,
    options: RequestOptions = {}
  ): Promise<T> {
    const url = this.buildUrl(path, options.query);
    const timeoutMs = options.timeoutMs ?? this.defaultTimeoutMs;
    const timeoutController = new AbortController();
    let timedOut = false;

    const timeoutHandle = globalThis.setTimeout(() => {
      timedOut = true;
      timeoutController.abort();
    }, timeoutMs);

    const onCallerAbort = () => {
      timeoutController.abort();
    };
    if (options.signal) {
      if (options.signal.aborted) {
        globalThis.clearTimeout(timeoutHandle);
        timeoutController.abort();
      } else {
        options.signal.addEventListener("abort", onCallerAbort, { once: true });
      }
    }

    const headers: Record<string, string> = {
      Accept: "application/json",
    };
    let serializedBody: string | undefined;
    if (body !== undefined) {
      headers["Content-Type"] = "application/json";
      serializedBody = JSON.stringify(body);
    }

    let response: Response;
    try {
      response = await this.fetchImpl(url, {
        method,
        headers,
        body: serializedBody,
        signal: timeoutController.signal,
      });
    } catch (error) {
      if (timedOut) {
        throw new ApiError({
          message: `Request timed out after ${timeoutMs} ms.`,
          status: null,
          code: "TIMEOUT_ERROR",
          kind: "TIMEOUT_ERROR",
        });
      }
      if (options.signal?.aborted) {
        throw error;
      }
      throw new ApiError({
        message: "Unable to reach the PromoForge backend service.",
        status: null,
        code: "NETWORK_ERROR",
        kind: "NETWORK_ERROR",
      });
    } finally {
      globalThis.clearTimeout(timeoutHandle);
      if (options.signal) {
        options.signal.removeEventListener("abort", onCallerAbort);
      }
    }

    const rawText = await response.text();
    let parsedBody: unknown = null;
    if (rawText.trim().length > 0) {
      try {
        parsedBody = JSON.parse(rawText) as unknown;
      } catch {
        if (!response.ok) {
          throw buildHttpApiError(response.status, null, response.statusText);
        }
        throw new ApiError({
          message: "Backend returned invalid JSON response.",
          status: response.status,
          code: "INVALID_RESPONSE",
          kind: "INVALID_RESPONSE",
          payload: rawText,
        });
      }
    }

    if (!response.ok) {
      throw buildHttpApiError(response.status, parsedBody, response.statusText);
    }

    return parsedBody as T;
  }

  get<T>(path: string, options?: RequestOptions): Promise<T> {
    return this.request<T>("GET", path, undefined, options);
  }

  post<T>(path: string, body?: unknown, options?: RequestOptions): Promise<T> {
    return this.request<T>("POST", path, body, options);
  }

  put<T>(path: string, body?: unknown, options?: RequestOptions): Promise<T> {
    return this.request<T>("PUT", path, body, options);
  }

  // --- Health & Readiness ---

  getHealth(options?: RequestOptions): Promise<HealthResponse> {
    return this.get<HealthResponse>("/health", options);
  }

  getReady(options?: RequestOptions): Promise<HealthResponse> {
    return this.get<HealthResponse>("/ready", options);
  }

  // --- Rule Sets ---

  listRuleSets(
    params: { limit?: number; offset?: number } = {},
    options?: RequestOptions
  ): Promise<RuleSetListResponse> {
    return this.get<RuleSetListResponse>("/rule-sets", {
      ...options,
      query: {
        limit: params.limit ?? 50,
        offset: params.offset ?? 0,
      },
    });
  }

  getRuleSet(
    ruleSetCode: string,
    options?: RequestOptions
  ): Promise<RuleSetDetailResponse> {
    return this.get<RuleSetDetailResponse>(
      `/rule-sets/${encodeURIComponent(ruleSetCode)}`,
      options
    );
  }

  createRuleSet(
    payload: RuleSetCreateRequest,
    options?: RequestOptions
  ): Promise<RuleSetDetailResponse> {
    return this.post<RuleSetDetailResponse>("/rule-sets", payload, options);
  }

  updateRuleSetDraft(
    ruleSetCode: string,
    payload: RuleSetDraftUpdateRequest,
    options?: RequestOptions
  ): Promise<RuleSetDetailResponse> {
    return this.put<RuleSetDetailResponse>(
      `/rule-sets/${encodeURIComponent(ruleSetCode)}/draft`,
      payload,
      options
    );
  }

  publishRuleSet(
    ruleSetCode: string,
    payload: RuleSetPublishRequest = {},
    options?: RequestOptions
  ): Promise<RuleSetPublishResponse> {
    return this.post<RuleSetPublishResponse>(
      `/rule-sets/${encodeURIComponent(ruleSetCode)}/publish`,
      payload,
      options
    );
  }

  listRuleSetVersions(
    ruleSetCode: string,
    params: { limit?: number; offset?: number } = {},
    options?: RequestOptions
  ): Promise<RuleSetVersionHistoryResponse> {
    return this.get<RuleSetVersionHistoryResponse>(
      `/rule-sets/${encodeURIComponent(ruleSetCode)}/versions`,
      {
        ...options,
        query: {
          limit: params.limit ?? 50,
          offset: params.offset ?? 0,
        },
      }
    );
  }

  getRuleSetVersion(
    ruleSetCode: string,
    versionNumber: number,
    options?: RequestOptions
  ): Promise<RuleSetVersionDetailResponse> {
    return this.get<RuleSetVersionDetailResponse>(
      `/rule-sets/${encodeURIComponent(ruleSetCode)}/versions/${versionNumber}`,
      options
    );
  }

  // --- Pricing & Replay ---

  createPricingQuote(
    payload: PricingQuoteRequest,
    options?: RequestOptions
  ): Promise<PricingQuoteResponse> {
    return this.post<PricingQuoteResponse>("/pricing/quote", payload, options);
  }

  getPersistedQuote(
    quoteId: string,
    options?: RequestOptions
  ): Promise<PersistedQuoteResponse> {
    return this.get<PersistedQuoteResponse>(
      `/pricing/quotes/${encodeURIComponent(quoteId)}`,
      options
    );
  }

  replayPersistedQuote(
    quoteId: string,
    options?: RequestOptions
  ): Promise<QuoteReplayResponse> {
    return this.get<QuoteReplayResponse>(
      `/pricing/quotes/${encodeURIComponent(quoteId)}/replay`,
      options
    );
  }

  // --- Redemptions ---

  reserveRedemption(
    payload: RedemptionReserveRequest,
    options?: RequestOptions
  ): Promise<RedemptionResponse> {
    return this.post<RedemptionResponse>("/redemptions/reserve", payload, options);
  }

  confirmRedemption(
    redemptionId: string,
    payload: RedemptionConfirmRequest = {},
    options?: RequestOptions
  ): Promise<RedemptionResponse> {
    return this.post<RedemptionResponse>(
      `/redemptions/${encodeURIComponent(redemptionId)}/confirm`,
      payload,
      options
    );
  }

  releaseRedemption(
    redemptionId: string,
    options?: RequestOptions
  ): Promise<RedemptionResponse> {
    return this.post<RedemptionResponse>(
      `/redemptions/${encodeURIComponent(redemptionId)}/release`,
      undefined,
      options
    );
  }

  checkRedemptionEligibility(
    params: {
      customer_id: string;
      rule_set_code?: string;
      rule_id?: string | null;
      include_reserved?: boolean;
    },
    options?: RequestOptions
  ): Promise<RedemptionEligibilityResponse> {
    return this.get<RedemptionEligibilityResponse>("/redemptions/eligibility", {
      ...options,
      query: {
        customer_id: params.customer_id,
        rule_set_code: params.rule_set_code,
        rule_id: params.rule_id,
        include_reserved: params.include_reserved,
      },
    });
  }

  getRedemption(
    redemptionId: string,
    options?: RequestOptions
  ): Promise<RedemptionResponse> {
    return this.get<RedemptionResponse>(
      `/redemptions/${encodeURIComponent(redemptionId)}`,
      options
    );
  }
}

export const apiClient = new ApiClient();
