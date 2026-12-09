import type { BadgeTone } from "../../components/ui";
import { extractApiValidationDetails, isApiError } from "../../lib/api";
import { isValidUuid } from "../../lib/utils/format";
import type {
  RedemptionReserveRequest,
  RedemptionStatus,
} from "../../types/api";

export { isValidUuid };

export interface RedemptionStatusPresentation {
  tone: BadgeTone;
  label: string;
  description: string;
  isTerminal: boolean;
}

export const REDEMPTION_STATUS_META: Record<
  RedemptionStatus,
  RedemptionStatusPresentation
> = {
  RESERVED: {
    tone: "info",
    label: "RESERVED",
    description:
      "Active short-TTL reservation hold. Must be confirmed strictly before expires_at or released explicitly.",
    isTerminal: false,
  },
  CONFIRMED: {
    tone: "success",
    label: "CONFIRMED",
    description:
      "Finalized claim enforcing the once-per-30-days lock until active_until. No further transitions allowed.",
    isTerminal: true,
  },
  RELEASED: {
    tone: "neutral",
    label: "RELEASED",
    description:
      "Hold was explicitly released before confirmation; customer eligibility is restored.",
    isTerminal: true,
  },
  EXPIRED: {
    tone: "warning",
    label: "EXPIRED",
    description:
      "Reservation TTL elapsed before confirmation. Expired holds cannot be confirmed and are inactive.",
    isTerminal: true,
  },
};

export interface EligibilityFormErrors {
  ruleSetCode?: string;
  customerId?: string;
  ruleId?: string;
}

export function validateEligibilityForm(params: {
  ruleSetCode: string;
  customerId: string;
  ruleId: string;
}): { errors: EligibilityFormErrors; isValid: boolean } {
  const errors: EligibilityFormErrors = {};
  const rs = params.ruleSetCode.trim();
  const cust = params.customerId.trim();
  const rule = params.ruleId.trim();

  if (!rs) {
    errors.ruleSetCode = "Rule-set code is required.";
  } else if (rs.length > 64) {
    errors.ruleSetCode = "Rule-set code must be at most 64 characters.";
  }

  if (!cust) {
    errors.customerId = "Customer ID is required.";
  } else if (cust.length > 128) {
    errors.customerId = "Customer ID must be at most 128 characters.";
  }

  if (rule.length > 128) {
    errors.ruleId = "Rule ID must be at most 128 characters.";
  }

  return {
    errors,
    isValid: Object.keys(errors).length === 0,
  };
}

export interface ReserveFormErrors {
  ruleSetCode?: string;
  customerId?: string;
  ruleId?: string;
  branchId?: string;
  quoteId?: string;
  ttlSeconds?: string;
}

export function validateAndBuildReservePayload(params: {
  ruleSetCode: string;
  customerId: string;
  ruleId: string;
  branchId: string;
  quoteId: string;
  ttlSeconds: string;
}): {
  errors: ReserveFormErrors;
  isValid: boolean;
  payload: RedemptionReserveRequest | null;
} {
  const errors: ReserveFormErrors = {};
  const rs = params.ruleSetCode.trim();
  const cust = params.customerId.trim();
  const rule = params.ruleId.trim();
  const branch = params.branchId.trim();
  const quote = params.quoteId.trim();
  const ttlRaw = params.ttlSeconds.trim();

  if (!rs) {
    errors.ruleSetCode = "Rule-set code is required.";
  } else if (rs.length > 64) {
    errors.ruleSetCode = "Rule-set code must be at most 64 characters.";
  }

  if (!cust) {
    errors.customerId = "Customer ID is required.";
  } else if (cust.length > 128) {
    errors.customerId = "Customer ID must be at most 128 characters.";
  }

  if (!rule) {
    errors.ruleId = "Rule ID is required.";
  } else if (rule.length > 128) {
    errors.ruleId = "Rule ID must be at most 128 characters.";
  }

  if (branch.length > 128) {
    errors.branchId = "Branch ID must be at most 128 characters.";
  }

  if (quote.length > 0 && !isValidUuid(quote)) {
    errors.quoteId = "quote_id must be a valid UUID when provided.";
  }

  let parsedTtl: number | null = null;
  if (ttlRaw.length > 0) {
    if (!/^\d+$/.test(ttlRaw)) {
      errors.ttlSeconds = "TTL must be an integer between 1 and 86400 seconds.";
    } else {
      const ttl = Number.parseInt(ttlRaw, 10);
      if (!Number.isSafeInteger(ttl) || ttl < 1 || ttl > 86_400) {
        errors.ttlSeconds =
          "TTL must be an integer between 1 and 86400 seconds.";
      } else {
        parsedTtl = ttl;
      }
    }
  }

  if (Object.keys(errors).length > 0) {
    return { errors, isValid: false, payload: null };
  }

  return {
    errors,
    isValid: true,
    payload: {
      rule_set_code: rs,
      customer_id: cust,
      rule_id: rule,
      branch_id: branch.length > 0 ? branch : null,
      quote_id: quote.length > 0 ? quote : null,
      ttl_seconds: parsedTtl,
    },
  };
}

export function extractRedemptionApiError(error: unknown): {
  title: string;
  message: string;
  details: string[];
  code: string | null;
  status: number | null;
} {
  if (!isApiError(error)) {
    return {
      title: "Redemption request failed",
      message: "An unexpected error occurred.",
      details: [],
      code: null,
      status: null,
    };
  }

  let title = `Request Error (${error.code})`;
  if (error.code === "ALREADY_REDEEMED_30D") {
    title = "30-Day Claim Conflict (409 ALREADY_REDEEMED_30D)";
  } else if (error.code === "RESERVATION_EXPIRED") {
    title = "Reservation Expired (409 RESERVATION_EXPIRED)";
  } else if (error.code === "INVALID_RESERVATION_STATE") {
    title = "Invalid State Transition (409 INVALID_RESERVATION_STATE)";
  } else if (error.status === 404) {
    title = "Resource Not Found (404)";
  } else if (error.status === 422) {
    title = "Validation Error (422)";
  } else if (error.status === 503) {
    title = "Backend Unavailable (503)";
  }

  return {
    title,
    message: error.message,
    details: extractApiValidationDetails(error.details),
    code: error.code,
    status: error.status,
  };
}
