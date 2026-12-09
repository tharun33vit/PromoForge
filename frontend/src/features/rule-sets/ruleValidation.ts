import type {
  BundleComponent,
  OrderReward,
  PromotionRule,
} from "../../types/api";
import { extractApiValidationDetails, isApiError } from "../../lib/api";

export type PromotionRuleType = PromotionRule["rule_type"];

export const RULE_TYPE_LABELS: Record<PromotionRuleType, string> = {
  percentage: "Percentage Discount",
  fixed: "Fixed Amount Discount",
  buy_x_get_y: "Buy X Get Y Free",
  bundle_price: "Bundle Price",
  order_spend_threshold: "Order Spend Threshold",
  nth_visit: "Nth Visit in Month",
};

export interface CreateRuleSetFieldErrors {
  code?: string;
  name?: string;
  currency?: string;
}

export function validateCreateRuleSetForm(input: {
  code: string;
  name: string;
  currency: string;
}): CreateRuleSetFieldErrors {
  const errors: CreateRuleSetFieldErrors = {};
  const trimmedCode = input.code.trim();
  const trimmedName = input.name.trim();
  const trimmedCurrency = input.currency.trim().toUpperCase();

  if (trimmedCode.length === 0) {
    errors.code = "Rule-set code is required.";
  } else if (trimmedCode.length > 64) {
    errors.code = "Rule-set code must be at most 64 characters.";
  }

  if (trimmedName.length === 0) {
    errors.name = "Display name is required.";
  } else if (trimmedName.length > 200) {
    errors.name = "Display name must be at most 200 characters.";
  }

  if (!/^[A-Z]{3}$/.test(trimmedCurrency)) {
    errors.currency = "Currency must be a 3-letter ASCII ISO code (e.g. USD, EUR).";
  }

  return errors;
}

export function createDefaultRuleForType(
  ruleType: PromotionRuleType,
  currency: string,
  indexHint: number = 1,
  existing?: PromotionRule
): PromotionRule {
  const base = {
    rule_id: existing?.rule_id ?? `RULE_${indexHint}`,
    name: existing?.name ?? `New ${RULE_TYPE_LABELS[ruleType]}`,
    currency: currency.toUpperCase(),
    priority: existing?.priority ?? 100,
    exclusivity_group: existing?.exclusivity_group ?? null,
    stackable: existing?.stackable ?? false,
    customer_eligibility: existing?.customer_eligibility ?? {
      nth_visit_in_month: null,
      once_per_30_days: false,
    },
    validity: existing?.validity ?? {
      active: true,
      valid_from: null,
      valid_until: null,
    },
  };

  switch (ruleType) {
    case "percentage":
      return {
        ...base,
        rule_type: "percentage",
        target_scope: "item",
        targets: ["SKU-1"],
        percent_bps: 1000,
      };
    case "fixed":
      return {
        ...base,
        rule_type: "fixed",
        target_scope: "item",
        targets: ["SKU-1"],
        amount_minor: 500,
      };
    case "buy_x_get_y":
      return {
        ...base,
        rule_type: "buy_x_get_y",
        buy_scope: "item",
        buy_targets: ["SKU-1"],
        buy_quantity: 2,
        get_scope: "item",
        get_targets: ["SKU-1"],
        get_quantity: 1,
      };
    case "bundle_price":
      return {
        ...base,
        rule_type: "bundle_price",
        components: [{ target_scope: "item", target: "SKU-1", quantity: 2 }],
        bundle_price_minor: 1500,
      };
    case "order_spend_threshold":
      return {
        ...base,
        rule_type: "order_spend_threshold",
        threshold_minor: 5000,
        reward: { kind: "fixed", amount_minor: 500 },
      };
    case "nth_visit":
      return {
        ...base,
        rule_type: "nth_visit",
        nth_visit: 3,
        reward: { kind: "percentage", percent_bps: 1000 },
      };
  }
}

export function validateOrderReward(
  reward: OrderReward,
  prefix: string
): string[] {
  const issues: string[] = [];
  if (reward.kind === "percentage") {
    if (
      !Number.isInteger(reward.percent_bps) ||
      reward.percent_bps < 1 ||
      reward.percent_bps > 10_000
    ) {
      issues.push(
        `${prefix}: percentage reward percent_bps must be an integer between 1 and 10000.`
      );
    }
  } else {
    if (!Number.isInteger(reward.amount_minor) || reward.amount_minor < 1) {
      issues.push(
        `${prefix}: fixed reward amount_minor must be an integer >= 1.`
      );
    }
  }
  return issues;
}

function checkTargetsList(
  targets: readonly string[],
  fieldLabel: string
): string | null {
  if (targets.length === 0) {
    return `${fieldLabel} must include at least one non-empty target.`;
  }
  const cleaned = targets.map((t) => t.trim());
  if (cleaned.some((t) => t.length === 0)) {
    return `${fieldLabel} cannot contain blank targets.`;
  }
  if (new Set(cleaned).size !== cleaned.length) {
    return `${fieldLabel} cannot contain duplicate targets.`;
  }
  return null;
}

function checkComponentsList(
  components: readonly BundleComponent[]
): string | null {
  if (components.length === 0) {
    return "Bundle must contain at least one component.";
  }
  const seen = new Set<string>();
  for (const comp of components) {
    const trimmed = comp.target.trim();
    if (!trimmed) {
      return "Every bundle component requires a non-empty target.";
    }
    if (!Number.isInteger(comp.quantity) || comp.quantity < 1) {
      return `Component ${trimmed}: quantity must be an integer >= 1.`;
    }
    const key = `${comp.target_scope}:${trimmed}`;
    if (seen.has(key)) {
      return `Duplicate bundle component (${comp.target_scope}, ${trimmed}).`;
    }
    seen.add(key);
  }
  return null;
}

export interface DraftValidationResult {
  workspaceNameError: string | null;
  ruleErrors: Record<number, string[]>;
  isValid: boolean;
}

export function validateDraftEditor(params: {
  name: string;
  currency: string;
  rules: readonly PromotionRule[];
}): DraftValidationResult {
  const { name, currency, rules } = params;
  const trimmedName = name.trim();
  let workspaceNameError: string | null = null;
  if (trimmedName.length === 0) {
    workspaceNameError = "Display name must not be blank.";
  } else if (trimmedName.length > 200) {
    workspaceNameError = "Display name must be at most 200 characters.";
  }

  const ruleErrors: Record<number, string[]> = {};
  const seenRuleIds = new Set<string>();

  rules.forEach((rule, index) => {
    const errors: string[] = [];
    const ruleId = rule.rule_id.trim();
    if (!ruleId) {
      errors.push("rule_id must be a non-empty string.");
    } else if (seenRuleIds.has(ruleId)) {
      errors.push(`Duplicate rule_id '${ruleId}' in draft.`);
    } else {
      seenRuleIds.add(ruleId);
    }

    if (!rule.name.trim()) {
      errors.push("Rule name must be a non-empty string.");
    }

    if (rule.currency && rule.currency.toUpperCase() !== currency.toUpperCase()) {
      errors.push(
        `Rule currency ${rule.currency} must match ruleset currency ${currency}.`
      );
    }

    if (!Number.isInteger(rule.priority ?? 0)) {
      errors.push("priority must be a whole integer.");
    }

    if (rule.validity?.valid_from && rule.validity?.valid_until) {
      const fromTime = Date.parse(rule.validity.valid_from);
      const untilTime = Date.parse(rule.validity.valid_until);
      if (Number.isNaN(fromTime) || Number.isNaN(untilTime)) {
        errors.push("valid_from and valid_until must be valid ISO timestamps.");
      } else if (fromTime > untilTime) {
        errors.push("valid_from must be earlier than or equal to valid_until.");
      }
    }

    switch (rule.rule_type) {
      case "percentage": {
        const tgtErr = checkTargetsList(rule.targets, "targets");
        if (tgtErr) errors.push(tgtErr);
        if (
          !Number.isInteger(rule.percent_bps) ||
          rule.percent_bps < 1 ||
          rule.percent_bps > 10_000
        ) {
          errors.push("percent_bps must be an integer between 1 and 10000.");
        }
        break;
      }
      case "fixed": {
        const tgtErr = checkTargetsList(rule.targets, "targets");
        if (tgtErr) errors.push(tgtErr);
        if (!Number.isInteger(rule.amount_minor) || rule.amount_minor < 1) {
          errors.push("amount_minor must be an integer >= 1.");
        }
        break;
      }
      case "buy_x_get_y": {
        const buyErr = checkTargetsList(rule.buy_targets, "buy_targets");
        if (buyErr) errors.push(buyErr);
        const getErr = checkTargetsList(rule.get_targets, "get_targets");
        if (getErr) errors.push(getErr);
        if (!Number.isInteger(rule.buy_quantity) || rule.buy_quantity < 1) {
          errors.push("buy_quantity must be an integer >= 1.");
        }
        if (!Number.isInteger(rule.get_quantity) || rule.get_quantity < 1) {
          errors.push("get_quantity must be an integer >= 1.");
        }
        break;
      }
      case "bundle_price": {
        const compErr = checkComponentsList(rule.components);
        if (compErr) errors.push(compErr);
        if (
          !Number.isInteger(rule.bundle_price_minor) ||
          rule.bundle_price_minor < 0
        ) {
          errors.push("bundle_price_minor must be an integer >= 0.");
        }
        break;
      }
      case "order_spend_threshold": {
        if (
          !Number.isInteger(rule.threshold_minor) ||
          rule.threshold_minor < 0
        ) {
          errors.push("threshold_minor must be an integer >= 0.");
        }
        errors.push(...validateOrderReward(rule.reward, "Order reward"));
        break;
      }
      case "nth_visit": {
        if (!Number.isInteger(rule.nth_visit) || rule.nth_visit < 1) {
          errors.push("nth_visit must be an integer >= 1.");
        }
        if (
          rule.customer_eligibility?.nth_visit_in_month !== null &&
          rule.customer_eligibility?.nth_visit_in_month !== undefined &&
          rule.customer_eligibility.nth_visit_in_month !== rule.nth_visit
        ) {
          errors.push(
            "customer_eligibility.nth_visit_in_month must match nth_visit when set."
          );
        }
        errors.push(...validateOrderReward(rule.reward, "Visit reward"));
        break;
      }
    }

    if (errors.length > 0) {
      ruleErrors[index] = errors;
    }
  });

  return {
    workspaceNameError,
    ruleErrors,
    isValid:
      workspaceNameError === null && Object.keys(ruleErrors).length === 0,
  };
}

export function sanitizeRuleForPayload(
  rule: PromotionRule,
  currency: string
): PromotionRule {
  const normalizedBase = {
    rule_id: rule.rule_id.trim(),
    name: rule.name.trim(),
    currency: currency.toUpperCase(),
    priority: rule.priority ?? 0,
    exclusivity_group:
      rule.exclusivity_group && rule.exclusivity_group.trim().length > 0
        ? rule.exclusivity_group.trim()
        : null,
    stackable: Boolean(rule.stackable),
    customer_eligibility: {
      nth_visit_in_month:
        rule.customer_eligibility?.nth_visit_in_month ?? null,
      once_per_30_days: Boolean(rule.customer_eligibility?.once_per_30_days),
    },
    validity: {
      active: rule.validity?.active ?? true,
      valid_from:
        rule.validity?.valid_from && rule.validity.valid_from.trim().length > 0
          ? rule.validity.valid_from.trim()
          : null,
      valid_until:
        rule.validity?.valid_until &&
        rule.validity.valid_until.trim().length > 0
          ? rule.validity.valid_until.trim()
          : null,
    },
  };

  switch (rule.rule_type) {
    case "percentage":
      return {
        ...normalizedBase,
        rule_type: "percentage",
        target_scope: rule.target_scope,
        targets: rule.targets.map((t) => t.trim()),
        percent_bps: rule.percent_bps,
      };
    case "fixed":
      return {
        ...normalizedBase,
        rule_type: "fixed",
        target_scope: rule.target_scope,
        targets: rule.targets.map((t) => t.trim()),
        amount_minor: rule.amount_minor,
      };
    case "buy_x_get_y":
      return {
        ...normalizedBase,
        rule_type: "buy_x_get_y",
        buy_scope: rule.buy_scope,
        buy_targets: rule.buy_targets.map((t) => t.trim()),
        buy_quantity: rule.buy_quantity,
        get_scope: rule.get_scope,
        get_targets: rule.get_targets.map((t) => t.trim()),
        get_quantity: rule.get_quantity,
      };
    case "bundle_price":
      return {
        ...normalizedBase,
        rule_type: "bundle_price",
        components: rule.components.map((c) => ({
          target_scope: c.target_scope,
          target: c.target.trim(),
          quantity: c.quantity,
        })),
        bundle_price_minor: rule.bundle_price_minor,
      };
    case "order_spend_threshold":
      return {
        ...normalizedBase,
        rule_type: "order_spend_threshold",
        threshold_minor: rule.threshold_minor,
        reward: rule.reward,
      };
    case "nth_visit":
      return {
        ...normalizedBase,
        rule_type: "nth_visit",
        nth_visit: rule.nth_visit,
        reward: rule.reward,
      };
  }
}

export function formatBackendApiErrorDetails(error: unknown): {
  summary: string;
  fieldMessages: string[];
} {
  if (!isApiError(error)) {
    return {
      summary: "An unexpected error occurred.",
      fieldMessages: [],
    };
  }

  return {
    summary: error.message,
    fieldMessages: extractApiValidationDetails(error.details),
  };
}
