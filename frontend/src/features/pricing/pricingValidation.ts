import { extractApiValidationDetails, isApiError } from "../../lib/api";
import type {
  CartItemInput,
  PersistedQuoteResponse,
  PricingQuoteRequest,
  PricingQuoteResponse,
  QuoteReplayResponse,
  ReplayStatus,
} from "../../types/api";

export interface CartLineDraft {
  uiKey: string;
  lineId: string;
  sku: string;
  category: string;
  quantityInput: string;
  unitPriceInput: string;
}

export interface CartLineValidationErrors {
  lineId?: string;
  sku?: string;
  category?: string;
  quantity?: string;
  unitPrice?: string;
}

export interface PricingFormErrors {
  ruleSetCode?: string;
  currency?: string;
  customerId?: string;
  branchId?: string;
  monthlyVisitCount?: string;
  evaluatedAt?: string;
  maxNodes?: string;
  maxTimeMs?: string;
  cart?: string;
  lineErrors: Record<string, CartLineValidationErrors>;
}

/**
 * Parse a non-negative decimal string (up to 2 fractional digits) into exact
 * integer minor units using pure integer arithmetic (zero floating-point math).
 */
export function parseMajorDecimalToMinor(
  raw: string
): { ok: true; minor: number } | { ok: false; error: string } {
  const trimmed = raw.trim();
  if (!trimmed) {
    return { ok: false, error: "Unit price is required." };
  }
  const match = /^(\d+)(?:\.(\d*))?$/.exec(trimmed);
  if (!match) {
    return {
      ok: false,
      error: "Enter a non-negative amount with up to 2 decimal places.",
    };
  }
  const wholePart = match[1];
  const fracPart = match[2] ?? "";
  if (fracPart.length > 2) {
    return {
      ok: false,
      error: "Use at most 2 decimal places for integer minor units.",
    };
  }
  const wholeInt = Number.parseInt(wholePart, 10);
  const paddedFrac = fracPart.padEnd(2, "0");
  const fracInt = Number.parseInt(paddedFrac, 10);
  const minor = wholeInt * 100 + fracInt;
  if (!Number.isSafeInteger(minor) || minor < 0) {
    return { ok: false, error: "Amount exceeds safe integer minor-unit range." };
  }
  return { ok: true, minor };
}

export function formatMinorToMajorInput(minor: number): string {
  const whole = Math.trunc(minor / 100);
  const rem = Math.abs(minor % 100);
  return `${whole}.${String(rem).padStart(2, "0")}`;
}

export function parsePositiveInt(
  raw: string
): { ok: true; value: number } | { ok: false } {
  const trimmed = raw.trim();
  if (!/^\d+$/.test(trimmed)) {
    return { ok: false };
  }
  const parsed = Number.parseInt(trimmed, 10);
  if (!Number.isSafeInteger(parsed) || parsed < 1) {
    return { ok: false };
  }
  return { ok: true, value: parsed };
}

export function validateAndBuildPricingRequest(params: {
  ruleSetCode: string;
  currency: string;
  customerId: string;
  branchId: string;
  monthlyVisitCount: string;
  evaluatedAt: string;
  maxNodes: string;
  maxTimeMs: string;
  enableDecomposition: boolean;
  lines: readonly CartLineDraft[];
}): {
  errors: PricingFormErrors;
  isValid: boolean;
  payload: PricingQuoteRequest | null;
} {
  const errors: PricingFormErrors = { lineErrors: {} };
  const cleanedRuleSet = params.ruleSetCode.trim();
  const cleanedCurrency = params.currency.trim().toUpperCase();
  const cleanedCustomerId = params.customerId.trim();
  const cleanedBranchId = params.branchId.trim();
  const cleanedEvaluatedAt = params.evaluatedAt.trim();
  const cleanedMaxNodes = params.maxNodes.trim();
  const cleanedMaxTimeMs = params.maxTimeMs.trim();

  if (!cleanedRuleSet) {
    errors.ruleSetCode = "Select or enter a rule-set code.";
  } else if (cleanedRuleSet.length > 64) {
    errors.ruleSetCode = "Rule-set code must be at most 64 characters.";
  }

  if (!/^[A-Z]{3}$/.test(cleanedCurrency)) {
    errors.currency = "Currency must be a 3-letter ASCII ISO code (e.g. USD).";
  }

  if (!cleanedCustomerId) {
    errors.customerId = "Customer ID is required.";
  } else if (cleanedCustomerId.length > 128) {
    errors.customerId = "Customer ID must be at most 128 characters.";
  }

  if (cleanedBranchId.length > 128) {
    errors.branchId = "Branch ID must be at most 128 characters.";
  }

  const visitParsed = parsePositiveInt(params.monthlyVisitCount);
  if (!visitParsed.ok) {
    errors.monthlyVisitCount = "Monthly visit count must be an integer >= 1.";
  }

  let parsedEvaluatedAt: string | null = null;
  if (cleanedEvaluatedAt.length > 0) {
    const ms = Date.parse(cleanedEvaluatedAt);
    if (Number.isNaN(ms)) {
      errors.evaluatedAt = "Evaluated timestamp must be a valid ISO 8601 datetime.";
    } else {
      parsedEvaluatedAt = cleanedEvaluatedAt;
    }
  }

  let parsedMaxNodes: number | null = null;
  if (cleanedMaxNodes.length > 0) {
    const nodes = parsePositiveInt(cleanedMaxNodes);
    if (!nodes.ok || nodes.value > 100_000) {
      errors.maxNodes = "max_nodes must be an integer between 1 and 100000.";
    } else {
      parsedMaxNodes = nodes.value;
    }
  }

  let parsedMaxTimeMs: number | null = null;
  if (cleanedMaxTimeMs.length > 0) {
    if (!/^\d+(?:\.\d+)?$/.test(cleanedMaxTimeMs)) {
      errors.maxTimeMs = "max_time_ms must be a positive number <= 5000.";
    } else {
      const val = Number(cleanedMaxTimeMs);
      if (!Number.isFinite(val) || val <= 0 || val > 5000) {
        errors.maxTimeMs = "max_time_ms must be > 0 and <= 5000.";
      } else {
        parsedMaxTimeMs = val;
      }
    }
  }

  if (params.lines.length === 0) {
    errors.cart = "Add at least one cart line before requesting a quote.";
  }

  const seenLineIds = new Set<string>();
  const builtItems: CartItemInput[] = [];

  for (const line of params.lines) {
    const rowErr: CartLineValidationErrors = {};
    const cleanedLineId = line.lineId.trim();
    const cleanedSku = line.sku.trim();
    const cleanedCategory = line.category.trim();

    if (!cleanedLineId) {
      rowErr.lineId = "Line ID required.";
    } else if (seenLineIds.has(cleanedLineId)) {
      rowErr.lineId = `Duplicate line ID '${cleanedLineId}'.`;
    } else {
      seenLineIds.add(cleanedLineId);
    }

    if (!cleanedSku) {
      rowErr.sku = "SKU required.";
    }

    if (!cleanedCategory) {
      rowErr.category = "Category required.";
    }

    const qtyParsed = parsePositiveInt(line.quantityInput);
    if (!qtyParsed.ok) {
      rowErr.quantity = "Integer >= 1.";
    }

    const priceParsed = parseMajorDecimalToMinor(line.unitPriceInput);
    if (!priceParsed.ok) {
      rowErr.unitPrice = priceParsed.error;
    }

    if (Object.keys(rowErr).length > 0) {
      errors.lineErrors[line.uiKey] = rowErr;
    } else if (qtyParsed.ok && priceParsed.ok) {
      builtItems.push({
        line_id: cleanedLineId,
        sku: cleanedSku,
        category: cleanedCategory,
        quantity: qtyParsed.value,
        unit_price_minor: priceParsed.minor,
      });
    }
  }

  const hasFieldError =
    Boolean(errors.ruleSetCode) ||
    Boolean(errors.currency) ||
    Boolean(errors.customerId) ||
    Boolean(errors.branchId) ||
    Boolean(errors.monthlyVisitCount) ||
    Boolean(errors.evaluatedAt) ||
    Boolean(errors.maxNodes) ||
    Boolean(errors.maxTimeMs) ||
    Boolean(errors.cart) ||
    Object.keys(errors.lineErrors).length > 0;

  if (hasFieldError || !visitParsed.ok) {
    return { errors, isValid: false, payload: null };
  }

  return {
    errors,
    isValid: true,
    payload: {
      rule_set_code: cleanedRuleSet,
      cart: {
        currency: cleanedCurrency,
        items: builtItems,
      },
      customer: {
        customer_id: cleanedCustomerId,
        branch_id: cleanedBranchId.length > 0 ? cleanedBranchId : null,
        monthly_visit_count: visitParsed.value,
      },
      evaluated_at: parsedEvaluatedAt,
      max_nodes: parsedMaxNodes,
      max_time_ms: parsedMaxTimeMs,
      enable_decomposition: params.enableDecomposition,
    },
  };
}

export const REPLAY_STATUS_METADATA: Record<
  ReplayStatus,
  {
    tone: "success" | "warning" | "error" | "info";
    label: string;
    description: string;
  }
> = {
  REPLAY_EXACT_MATCH: {
    tone: "success",
    label: "Exact Replay Match",
    description:
      "The optimization engine deterministically recomputed this quote against its historical immutable snapshot and matched all stored totals, line allocations, and trace entries bit-for-bit.",
  },
  STORED_SNAPSHOT_VERIFIED_TIME_LIMITED: {
    tone: "info",
    label: "Verified Historical Snapshot (Time-Limited)",
    description:
      "The original calculation terminated at a wall-clock TIME_LIMIT, so exact recomputation is skipped. Canonical rule-set SHA-256 checksum and stored quote conservation passed verification.",
  },
  STORED_SNAPSHOT_VERIFIED_ENGINE_MISMATCH: {
    tone: "warning",
    label: "Verified Historical Snapshot (Engine Version Mismatch)",
    description:
      "The running engine version differs from stored_engine_version. The historical quote and snapshot integrity were verified without substituting current calculation behavior.",
  },
  STORED_SNAPSHOT_VERIFIED_BUILD_MISMATCH: {
    tone: "warning",
    label: "Verified Historical Snapshot (Build Mismatch)",
    description:
      "The running engine build digest differs from stored_engine_build_id. Stored snapshot checksum and financial conservation verified cleanly without overwriting historical outputs.",
  },
  REPLAY_DIVERGENCE_DETECTED: {
    tone: "error",
    label: "Replay Divergence Detected",
    description:
      "Deterministic recomputation against the historical snapshot produced outputs differing from the stored quote record. Inspect mismatch_details and preserved stored values below.",
  },
};

export function extractPricingApiError(error: unknown): {
  title: string;
  message: string;
  details: string[];
} {
  if (!isApiError(error)) {
    return {
      title: "Pricing request failed",
      message: "An unexpected error occurred.",
      details: [],
    };
  }

  const title =
    error.status === 404
      ? "Resource Not Found (404)"
      : error.status === 422
        ? "Validation Error (422)"
        : error.status === 503
          ? "Backend Unavailable (503)"
          : `Request Error (${error.code})`;

  return {
    title,
    message: error.message,
    details: extractApiValidationDetails(error.details),
  };
}

export interface NormalizedQuoteDisplayModel {
  sourceKind: "live_quote" | "persisted_quote" | "replay_result";
  quoteId: string;
  ruleSetCode: string | null;
  ruleSetVersion: number;
  ruleSetVersionId: string;
  currency: string;
  evaluatedAt: string | null;
  createdAt: string | null;
  originalTotalMinor: number;
  totalDiscountMinor: number;
  finalTotalMinor: number;
  isSearchSpaceComplete: boolean | null;
  terminationReason: string;
  lines: PricingQuoteResponse["lines"];
  trace: PricingQuoteResponse["trace"];
  optimization: PricingQuoteResponse["optimization"];
  categoryByLineId: Record<string, string>;
  engineVersion?: string;
  engineBuildId?: string;
}

export function normalizeQuoteForDisplay(params: {
  liveQuote?: PricingQuoteResponse | null;
  liveLineCategories?: Record<string, string>;
  persistedQuote?: PersistedQuoteResponse | null;
  replayResult?: QuoteReplayResponse | null;
}): NormalizedQuoteDisplayModel | null {
  if (params.replayResult) {
    const rep = params.replayResult;
    const baseCategoryMap = params.persistedQuote
      ? Object.fromEntries(
          params.persistedQuote.cart_input.items.map((item) => [
            item.line_id,
            item.category,
          ])
        )
      : params.liveLineCategories ?? {};

    return {
      sourceKind: "replay_result",
      quoteId: rep.quote_id,
      ruleSetCode:
        params.liveQuote?.quote_id === rep.quote_id
          ? params.liveQuote.rule_set_code
          : null,
      ruleSetVersion: rep.rule_set_version,
      ruleSetVersionId: rep.rule_set_version_id,
      currency: rep.quote.currency,
      evaluatedAt: params.persistedQuote?.evaluated_at ?? params.liveQuote?.evaluated_at ?? null,
      createdAt: params.persistedQuote?.created_at ?? params.liveQuote?.created_at ?? null,
      originalTotalMinor: rep.quote.original_total_minor,
      totalDiscountMinor: rep.quote.total_discount_minor,
      finalTotalMinor: rep.quote.final_total_minor,
      isSearchSpaceComplete: null,
      terminationReason: rep.termination_reason,
      lines: rep.quote.lines,
      trace: rep.quote.trace,
      optimization: rep.quote.optimization,
      categoryByLineId: baseCategoryMap,
      engineVersion: rep.stored_engine_version,
      engineBuildId: rep.stored_engine_build_id,
    };
  }

  if (params.persistedQuote) {
    const pq = params.persistedQuote;
    return {
      sourceKind: "persisted_quote",
      quoteId: pq.quote_id,
      ruleSetCode: null,
      ruleSetVersion: pq.rule_set_version,
      ruleSetVersionId: pq.rule_set_version_id,
      currency: pq.currency,
      evaluatedAt: pq.evaluated_at,
      createdAt: pq.created_at,
      originalTotalMinor: pq.quote.original_total_minor,
      totalDiscountMinor: pq.quote.total_discount_minor,
      finalTotalMinor: pq.quote.final_total_minor,
      isSearchSpaceComplete: pq.is_search_space_complete,
      terminationReason: pq.termination_reason,
      lines: pq.quote.lines,
      trace: pq.quote.trace,
      optimization: pq.quote.optimization,
      categoryByLineId: Object.fromEntries(
        pq.cart_input.items.map((item) => [item.line_id, item.category])
      ),
      engineVersion: pq.engine_version,
      engineBuildId: pq.engine_build_id,
    };
  }

  if (params.liveQuote) {
    const lq = params.liveQuote;
    return {
      sourceKind: "live_quote",
      quoteId: lq.quote_id,
      ruleSetCode: lq.rule_set_code,
      ruleSetVersion: lq.rule_set_version,
      ruleSetVersionId: lq.rule_set_version_id,
      currency: lq.currency,
      evaluatedAt: lq.evaluated_at,
      createdAt: lq.created_at,
      originalTotalMinor: lq.original_total_minor,
      totalDiscountMinor: lq.total_discount_minor,
      finalTotalMinor: lq.final_total_minor,
      isSearchSpaceComplete: lq.is_search_space_complete,
      terminationReason: lq.termination_reason,
      lines: lq.lines,
      trace: lq.trace,
      optimization: lq.optimization,
      categoryByLineId: params.liveLineCategories ?? {},
    };
  }

  return null;
}
