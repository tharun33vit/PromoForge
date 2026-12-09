import type { BadgeTone } from "../../components/ui";
import type {
  LinePricingBreakdown,
  OptimalityStatus,
  PromotionRule,
  TerminationReason,
} from "../../types/api";

export type RejectionCategory =
  | "optimization_conflict"
  | "ineligible"
  | "budget"
  | "unknown";

export interface MappedRejectionReason {
  rawReason: string;
  code: string;
  category: RejectionCategory;
  categoryLabel: string;
  tone: BadgeTone;
  explanation: string;
  relatedRuleId: string | null;
}

const KNOWN_REJECTIONS: Record<
  string,
  Omit<MappedRejectionReason, "rawReason" | "relatedRuleId">
> = {
  worse_total: {
    code: "worse_total",
    category: "optimization_conflict",
    categoryLabel: "Lost Optimization",
    tone: "info",
    explanation:
      "Excluded by exact search because applying this rule yielded an equal or higher final payable total than the winning promotion combination.",
  },
  unit_conflict: {
    code: "unit_conflict",
    category: "optimization_conflict",
    categoryLabel: "Unit Conflict",
    tone: "info",
    explanation:
      "Target cart units were already claimed by a non-stackable promotion or higher-value selection in the winning combination.",
  },
  exclusive_with: {
    code: "exclusive_with",
    category: "optimization_conflict",
    categoryLabel: "Exclusivity Conflict",
    tone: "info",
    explanation:
      "Shares an exclusivity group with a winning promotion rule in the selected optimal solution.",
  },
  not_eligible: {
    code: "not_eligible",
    category: "ineligible",
    categoryLabel: "Ineligible",
    tone: "neutral",
    explanation:
      "Customer or cart eligibility conditions required by this promotion rule were not satisfied.",
  },
  no_matching_units: {
    code: "no_matching_units",
    category: "ineligible",
    categoryLabel: "No Matching Units",
    tone: "neutral",
    explanation:
      "No cart items matched this promotion's SKU, category, Buy-X-Get-Y, or bundle component requirements.",
  },
  below_threshold: {
    code: "below_threshold",
    category: "ineligible",
    categoryLabel: "Below Threshold",
    tone: "neutral",
    explanation:
      "Remaining eligible cart spend after unit-level discounts fell below this rule's minimum spend threshold.",
  },
  visit_mismatch: {
    code: "visit_mismatch",
    category: "ineligible",
    categoryLabel: "Visit Mismatch",
    tone: "neutral",
    explanation:
      "Customer monthly_visit_count did not match the Nth-visit requirement configured on this promotion.",
  },
  already_redeemed_30d: {
    code: "already_redeemed_30d",
    category: "ineligible",
    categoryLabel: "30-Day Claim Limit",
    tone: "warning",
    explanation:
      "Customer already holds an active RESERVED or CONFIRMED claim for this once_per_30_days promotion within the 30-day window.",
  },
  inactive: {
    code: "inactive",
    category: "ineligible",
    categoryLabel: "Inactive Rule",
    tone: "neutral",
    explanation:
      "Rule validity.active is set to false in this published rule-set snapshot.",
  },
  outside_validity_window: {
    code: "outside_validity_window",
    category: "ineligible",
    categoryLabel: "Outside Validity Window",
    tone: "neutral",
    explanation:
      "Quote evaluation timestamp falls outside this rule's valid_from / valid_until schedule.",
  },
  zero_saving: {
    code: "zero_saving",
    category: "ineligible",
    categoryLabel: "Zero Saving",
    tone: "neutral",
    explanation:
      "Applying this rule produced 0 minor units of additional discount (remaining payable already 0 or no cost reduction).",
  },
  budget_exhausted: {
    code: "budget_exhausted",
    category: "budget",
    categoryLabel: "Budget Cut-off",
    tone: "warning",
    explanation:
      "Compatible candidate could not be proven optimal before optimizer search node/time budget terminated.",
  },
};

export function mapRejectionReason(rawReason: string): MappedRejectionReason {
  const trimmed = rawReason.trim();

  if (trimmed.startsWith("exclusive_with ")) {
    const winner = trimmed.slice("exclusive_with ".length).trim();
    const base = KNOWN_REJECTIONS.exclusive_with;
    return {
      rawReason,
      ...base,
      relatedRuleId: winner || null,
      explanation: winner
        ? `Shares an exclusivity group with winning promotion '${winner}', so both cannot apply together.`
        : base.explanation,
    };
  }

  const known = KNOWN_REJECTIONS[trimmed];
  if (known) {
    return {
      rawReason,
      ...known,
      relatedRuleId: null,
    };
  }

  return {
    rawReason,
    code: trimmed || "unknown",
    category: "unknown",
    categoryLabel: "Other / Unmapped",
    tone: "warning",
    relatedRuleId: null,
    explanation:
      "Backend returned an unrecognized rejection reason code; displayed verbatim without interpretation.",
  };
}

export const OPTIMALITY_STATUS_EXPLANATIONS: Record<
  OptimalityStatus,
  {
    tone: BadgeTone;
    isProvenOptimal: boolean;
    headline: string;
    detail: string;
  }
> = {
  OPTIMAL: {
    tone: "success",
    isProvenOptimal: true,
    headline: "Proven Optimal Result",
    detail:
      "Branch-and-Bound search completed without hitting budget limits and mathematically proved no feasible rule subset lowers the final payable amount.",
  },
  NO_PROMOTIONS: {
    tone: "info",
    isProvenOptimal: true,
    headline: "No Applicable Promotions",
    detail:
      "Zero eligible promotion candidates applied to this cart; original subtotal is the optimal payable total.",
  },
  FEASIBLE_NOT_PROVEN: {
    tone: "warning",
    isProvenOptimal: false,
    headline: "Feasible Result (Optimality Not Proven)",
    detail:
      "The optimizer returned a valid discounted solution, but exhaustive optimality over the remaining branch frontier could not be proven.",
  },
  BUDGET_EXHAUSTED: {
    tone: "warning",
    isProvenOptimal: false,
    headline: "Best Found Within Search Budget (Not Proven Optimal)",
    detail:
      "Search halted upon reaching max_nodes or max_time_ms. The returned quote is valid and backed by best_lower_bound_minor / optimality_gap_minor.",
  },
  BUDGET_EXHAUSTED_FALLBACK: {
    tone: "warning",
    isProvenOptimal: false,
    headline: "Baseline Fallback Within Exhausted Budget",
    detail:
      "Search exhausted its execution budget before improving on the deterministic greedy baseline.",
  },
  INCOMPLETE_CANDIDATES: {
    tone: "warning",
    isProvenOptimal: false,
    headline: "Incomplete Candidate Space (Optimality Not Proven)",
    detail:
      "Candidate generation reached per-rule or total candidate limits before search, so combinations outside the generated candidate cap were not evaluated.",
  },
};

export const TERMINATION_REASON_EXPLANATIONS: Record<
  TerminationReason,
  string
> = {
  NONE: "Search completed naturally within configured bounds.",
  NODE_LIMIT: "Search stopped after reaching max_nodes.",
  TIME_LIMIT:
    "Search stopped after reaching max_time_ms wall-clock limit (live replay skips exact recomputation).",
  CANDIDATE_CAP:
    "Candidate enumeration reached max_candidates_per_rule or max_total_candidates.",
};

export function resolveAffectedLineIds(
  unitIds: readonly string[],
  lines: readonly LinePricingBreakdown[]
): string[] {
  const unitToLine = new Map<string, string>();
  for (const line of lines) {
    for (const u of line.unit_allocations) {
      unitToLine.set(u.unit_id, line.line_id);
    }
  }
  const found: string[] = [];
  for (const unitId of unitIds) {
    const lineId = unitToLine.get(unitId) ?? unitId.split(":")[0];
    if (lineId && !found.includes(lineId)) {
      found.push(lineId);
    }
  }
  return found;
}

export function buildRulesByIdMap(
  rules: readonly PromotionRule[] | null | undefined
): Record<string, PromotionRule> {
  if (!rules) {
    return {};
  }
  return Object.fromEntries(rules.map((r) => [r.rule_id, r]));
}
