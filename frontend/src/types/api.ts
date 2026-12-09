export type DatabaseStatus = "ok" | "unavailable";

export interface HealthResponse {
  status: string;
  service: string;
  environment: string;
  database: DatabaseStatus;
  sweeper_enabled: boolean;
  sweeper_running: boolean;
  cached_rule_sets: number;
}

export interface ApiErrorDetail {
  code: string;
  message: string;
  details: unknown;
}

export interface ApiErrorResponse {
  error: ApiErrorDetail;
}

export interface CustomerEligibility {
  nth_visit_in_month?: number | null;
  once_per_30_days?: boolean;
}

export interface ValidityWindow {
  active?: boolean;
  valid_from?: string | null;
  valid_until?: string | null;
}

export type OrderReward =
  | {
      kind: "percentage";
      percent_bps: number;
    }
  | {
      kind: "fixed";
      amount_minor: number;
    };

export interface PromotionRuleBase {
  rule_id: string;
  name: string;
  currency?: string;
  priority?: number;
  exclusivity_group?: string | null;
  stackable?: boolean;
  customer_eligibility?: CustomerEligibility;
  validity?: ValidityWindow;
}

export interface PercentageDiscountRule extends PromotionRuleBase {
  rule_type: "percentage";
  target_scope: "item" | "category";
  targets: string[];
  percent_bps: number;
}

export interface FixedDiscountRule extends PromotionRuleBase {
  rule_type: "fixed";
  target_scope: "item" | "category";
  targets: string[];
  amount_minor: number;
}

export interface BuyXGetYRule extends PromotionRuleBase {
  rule_type: "buy_x_get_y";
  buy_scope: "item" | "category";
  buy_targets: string[];
  buy_quantity: number;
  get_scope: "item" | "category";
  get_targets: string[];
  get_quantity: number;
}

export interface BundleComponent {
  target_scope: "item" | "category";
  target: string;
  quantity: number;
}

export interface BundlePriceRule extends PromotionRuleBase {
  rule_type: "bundle_price";
  components: BundleComponent[];
  bundle_price_minor: number;
}

export interface OrderSpendThresholdRule extends PromotionRuleBase {
  rule_type: "order_spend_threshold";
  threshold_minor: number;
  reward: OrderReward;
}

export interface NthVisitRule extends PromotionRuleBase {
  rule_type: "nth_visit";
  nth_visit: number;
  reward: OrderReward;
}

export type PromotionRule =
  | PercentageDiscountRule
  | FixedDiscountRule
  | BuyXGetYRule
  | BundlePriceRule
  | OrderSpendThresholdRule
  | NthVisitRule;

export interface ActiveVersionPointerResponse {
  active_version_id: string;
  active_version_number: number;
  published_at: string;
  published_by: string;
}

export interface RuleSetDetailResponse {
  id: string;
  code: string;
  name: string;
  currency: string;
  draft_revision: number;
  next_version_number: number;
  draft_rules: PromotionRule[];
  active_version: ActiveVersionPointerResponse | null;
  created_at: string;
  updated_at: string;
}

export interface RuleSetListResponse {
  total: number;
  limit: number;
  offset: number;
  rule_sets: RuleSetDetailResponse[];
}

export interface RuleSetCreateRequest {
  code: string;
  name: string;
  currency?: string;
  draft_rules?: PromotionRule[];
}

export interface RuleSetDraftUpdateRequest {
  expected_revision: number;
  draft_rules: PromotionRule[];
  name?: string | null;
}

export interface RuleSetPublishRequest {
  published_by?: string;
  version_id?: string | null;
}

export interface RuleSetPublishResponse {
  rule_set_id: string;
  rule_set_code: string;
  version_id: string;
  version_number: number;
  currency: string;
  content_sha256: string;
  published_at: string;
  published_by: string;
}

export interface RuleSetVersionSummaryResponse {
  id: string;
  rule_set_id: string;
  version_number: number;
  currency: string;
  content_sha256: string;
  created_by: string;
  created_at: string;
}

export interface RuleSetVersionHistoryResponse {
  rule_set_id: string;
  rule_set_code: string;
  total: number;
  limit: number;
  offset: number;
  versions: RuleSetVersionSummaryResponse[];
}

export interface RuleSetVersionDetailResponse {
  rule_set_id: string;
  rule_set_code: string;
  version_id: string;
  version_number: number;
  currency: string;
  content_sha256: string;
  rules: PromotionRule[];
  is_active: boolean;
  created_by: string;
  created_at: string;
}

export interface CartItemInput {
  line_id: string;
  sku: string;
  category: string;
  quantity: number;
  unit_price_minor: number;
}

export interface CartInput {
  currency: string;
  items: CartItemInput[];
}

export interface QuoteCustomerRequest {
  customer_id: string;
  branch_id?: string | null;
  monthly_visit_count?: number;
}

export interface PricingQuoteRequest {
  rule_set_code?: string;
  cart: CartInput;
  customer: QuoteCustomerRequest;
  evaluated_at?: string | null;
  max_nodes?: number | null;
  max_time_ms?: number | null;
  enable_decomposition?: boolean;
}

export type OptimalityStatus =
  | "OPTIMAL"
  | "FEASIBLE_NOT_PROVEN"
  | "BUDGET_EXHAUSTED"
  | "BUDGET_EXHAUSTED_FALLBACK"
  | "INCOMPLETE_CANDIDATES"
  | "NO_PROMOTIONS";

export type TerminationReason =
  | "NONE"
  | "NODE_LIMIT"
  | "TIME_LIMIT"
  | "CANDIDATE_CAP";

export type ReplayStatus =
  | "REPLAY_EXACT_MATCH"
  | "STORED_SNAPSHOT_VERIFIED_TIME_LIMITED"
  | "STORED_SNAPSHOT_VERIFIED_ENGINE_MISMATCH"
  | "STORED_SNAPSHOT_VERIFIED_BUILD_MISMATCH"
  | "REPLAY_DIVERGENCE_DETECTED";

export interface AppliedPromotion {
  rule: string;
  units: string[];
  saving: number;
}

export interface RejectedPromotion {
  rule: string;
  reason: string;
}

export interface PricingTrace {
  applied: AppliedPromotion[];
  rejected: RejectedPromotion[];
  version: number;
}

export interface OptimizationMetadata {
  nodes_explored: number;
  candidates_considered: number;
  pruned_branches: number;
  search_budget: number;
  optimality_status: OptimalityStatus;
  best_lower_bound_minor: number | null;
  optimality_gap_minor: number | null;
  elapsed_ms: number | null;
}

export interface UnitPricingAllocation {
  unit_id: string;
  line_id: string;
  sku: string;
  original_minor: number;
  direct_discount_minor: number;
  allocated_order_discount_minor: number;
  total_discount_minor: number;
  paid_minor: number;
}

export interface LinePricingBreakdown {
  line_id: string;
  sku: string;
  quantity: number;
  unit_price_minor: number;
  original_minor: number;
  direct_discount_minor: number;
  allocated_order_discount_minor: number;
  total_discount_minor: number;
  final_minor: number;
  unit_allocations: UnitPricingAllocation[];
}

export interface PricingQuoteResult {
  currency: string;
  rule_set_version: number;
  original_total_minor: number;
  total_discount_minor: number;
  final_total_minor: number;
  lines: LinePricingBreakdown[];
  trace: PricingTrace;
  optimization: OptimizationMetadata | null;
}

export interface PricingQuoteResponse {
  quote_id: string;
  rule_set_id: string;
  rule_set_code: string;
  rule_set_version_id: string;
  rule_set_version: number;
  currency: string;
  evaluated_at: string;
  created_at: string;
  original_total_minor: number;
  total_discount_minor: number;
  final_total_minor: number;
  lines: LinePricingBreakdown[];
  trace: PricingTrace;
  optimization: OptimizationMetadata | null;
  is_search_space_complete: boolean;
  termination_reason: TerminationReason;
}

export interface PersistedOptimizerConfig {
  max_nodes: number;
  max_time_ms: number | null;
  max_candidates_per_rule: number;
  max_total_candidates: number;
  enable_decomposition: boolean;
}

export interface CustomerContextSnapshot {
  customer_id: string;
  branch_id: string | null;
  monthly_visit_count: number;
  redeemed_rule_ids_30d: string[];
}

export interface PersistedQuoteResponse {
  quote_id: string;
  rule_set_id: string;
  rule_set_version_id: string;
  rule_set_version: number;
  currency: string;
  cart_input: CartInput;
  customer_context: CustomerContextSnapshot;
  evaluated_at: string;
  created_at: string;
  engine_version: string;
  engine_build_id: string;
  optimizer_config: PersistedOptimizerConfig;
  is_search_space_complete: boolean;
  termination_reason: TerminationReason;
  quote: PricingQuoteResult;
}

export interface QuoteReplayResponse {
  quote_id: string;
  verification_status: ReplayStatus;
  rule_set_id: string;
  rule_set_version_id: string;
  rule_set_version: number;
  termination_reason: TerminationReason;
  stored_engine_version: string;
  stored_engine_build_id: string;
  quote: PricingQuoteResult;
  recomputed_quote: PricingQuoteResult | null;
  mismatch_details: string | null;
}

export type RedemptionStatus =
  | "RESERVED"
  | "CONFIRMED"
  | "RELEASED"
  | "EXPIRED";

export interface RedemptionReserveRequest {
  rule_set_code?: string;
  customer_id: string;
  rule_id: string;
  branch_id?: string | null;
  quote_id?: string | null;
  ttl_seconds?: number | null;
}

export interface RedemptionConfirmRequest {
  order_id?: string | null;
}

export interface RedemptionResponse {
  redemption_id: string;
  rule_set_id: string;
  rule_set_version_id: string;
  quote_id: string | null;
  customer_id: string;
  rule_id: string;
  branch_id: string | null;
  order_id: string | null;
  status: RedemptionStatus;
  ttl_seconds: number;
  window_days: number;
  reserved_at: string;
  expires_at: string;
  effective_from: string;
  active_until: string;
  confirmed_at: string | null;
  released_at: string | null;
}

export interface RedemptionEligibilityResponse {
  rule_set_id: string;
  rule_set_code: string;
  customer_id: string;
  rule_id: string | null;
  eligible: boolean;
  active_redeemed_rule_ids: string[];
}
