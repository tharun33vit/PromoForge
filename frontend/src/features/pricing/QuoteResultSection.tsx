import { RotateCcw } from "lucide-react";
import { StatusBanner } from "../../components/feedback/StatusBanner";
import {
  Badge,
  Button,
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "../../components/ui";
import { formatMinorCurrency } from "../../lib/utils/format";
import type {
  PersistedOptimizerConfig,
  PromotionRule,
  QuoteReplayResponse,
} from "../../types/api";
import { LineAndUnitBreakdownSection } from "./LineAndUnitBreakdownSection";
import { OptimizerAndProvenanceSection } from "./OptimizerAndProvenanceSection";
import {
  REPLAY_STATUS_METADATA,
  type NormalizedQuoteDisplayModel,
} from "./pricingValidation";
import { buildRulesByIdMap } from "./traceHelpers";
import { TraceAppliedSection } from "./TraceAppliedSection";
import { TraceRejectedSection } from "./TraceRejectedSection";

export interface QuoteResultSectionProps {
  quote: NormalizedQuoteDisplayModel;
  replayResponse: QuoteReplayResponse | null;
  optimizerConfig?: PersistedOptimizerConfig | null;
  snapshotRules?: PromotionRule[] | null;
  isReplaying: boolean;
  onReplayQuote: (quoteId: string) => void;
}

export function QuoteResultSection({
  quote,
  replayResponse,
  optimizerConfig = null,
  snapshotRules = null,
  isReplaying,
  onReplayQuote,
}: QuoteResultSectionProps) {
  const replayMeta = replayResponse
    ? REPLAY_STATUS_METADATA[replayResponse.verification_status]
    : null;
  const rulesById = buildRulesByIdMap(snapshotRules);

  return (
    <div className="space-y-6" data-testid="quote-result-section">
      {replayResponse && replayMeta ? (
        <Card>
          <CardHeader>
            <div>
              <div className="flex flex-wrap items-center gap-2">
                <CardTitle>Historical Replay Verification</CardTitle>
                <Badge tone={replayMeta.tone} dot>
                  {replayResponse.verification_status}
                </Badge>
              </div>
              <CardDescription>{replayMeta.description}</CardDescription>
            </div>
          </CardHeader>
          <CardContent className="space-y-3">
            {replayResponse.mismatch_details ? (
              <StatusBanner
                tone="error"
                title="Detected Divergence Details"
                message={replayResponse.mismatch_details}
              />
            ) : null}

            <dl className="grid grid-cols-1 gap-4 text-xs sm:grid-cols-3">
              <div>
                <dt className="font-medium text-slate-500">
                  Stored Engine Version
                </dt>
                <dd className="mt-1 font-mono text-slate-900">
                  {replayResponse.stored_engine_version}
                </dd>
              </div>
              <div>
                <dt className="font-medium text-slate-500">
                  Stored Engine Build ID
                </dt>
                <dd className="mt-1 font-mono text-slate-900">
                  {replayResponse.stored_engine_build_id}
                </dd>
              </div>
              <div>
                <dt className="font-medium text-slate-500">
                  Original Termination Reason
                </dt>
                <dd className="mt-1 font-mono text-slate-900">
                  {replayResponse.termination_reason}
                </dd>
              </div>
            </dl>
          </CardContent>
        </Card>
      ) : null}

      {/* Summary hierarchy card */}
      <Card>
        <CardHeader>
          <div>
            <div className="flex flex-wrap items-center gap-2">
              <CardTitle>
                {quote.sourceKind === "live_quote"
                  ? "Calculated Pricing Quote"
                  : quote.sourceKind === "persisted_quote"
                    ? "Retrieved Stored Quote"
                    : "Verified Historical Quote"}
              </CardTitle>
              <Badge tone="info" className="font-mono">
                {quote.currency}
              </Badge>
              <Badge tone="success">v{quote.ruleSetVersion}</Badge>
              {quote.optimization ? (
                <Badge
                  tone={
                    quote.optimization.optimality_status === "OPTIMAL" ||
                    quote.optimization.optimality_status === "NO_PROMOTIONS"
                      ? "success"
                      : "warning"
                  }
                >
                  {quote.optimization.optimality_status}
                </Badge>
              ) : null}
            </div>
            <CardDescription className="font-mono text-xs">
              quote_id: {quote.quoteId}
            </CardDescription>
          </div>

          <Button
            size="sm"
            variant="secondary"
            disabled={isReplaying}
            onClick={() => onReplayQuote(quote.quoteId)}
            leftIcon={<RotateCcw aria-hidden="true" className="h-3.5 w-3.5" />}
          >
            {isReplaying ? "Replaying…" : "Replay Quote"}
          </Button>
        </CardHeader>

        <CardContent>
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
            <div className="rounded-md border border-slate-200 bg-slate-50/70 p-4">
              <p className="text-xs font-medium uppercase tracking-wide text-slate-500">
                Original Cart Subtotal
              </p>
              <p className="mt-1.5 tabular-nums text-xl font-semibold text-slate-900">
                {formatMinorCurrency(quote.originalTotalMinor, quote.currency)}
              </p>
              <p className="mt-0.5 font-mono text-[11px] text-slate-500">
                {quote.originalTotalMinor} minor units
              </p>
            </div>

            <div className="rounded-md border border-emerald-200 bg-emerald-50/60 p-4">
              <p className="text-xs font-medium uppercase tracking-wide text-emerald-800">
                Total Savings
              </p>
              <p className="mt-1.5 tabular-nums text-xl font-semibold text-emerald-800">
                −{formatMinorCurrency(quote.totalDiscountMinor, quote.currency)}
              </p>
              <p className="mt-0.5 font-mono text-[11px] text-emerald-700">
                {quote.totalDiscountMinor} minor units saved
              </p>
            </div>

            <div className="rounded-md border-2 border-blue-600 bg-blue-50/40 p-4">
              <p className="text-xs font-semibold uppercase tracking-wide text-blue-800">
                Final Payable Amount
              </p>
              <p
                data-testid="final-payable-amount"
                className="mt-1.5 tabular-nums text-2xl font-bold text-slate-900"
              >
                {formatMinorCurrency(quote.finalTotalMinor, quote.currency)}
              </p>
              <p className="mt-0.5 font-mono text-[11px] text-blue-800">
                {quote.finalTotalMinor} minor units
              </p>
            </div>
          </div>
        </CardContent>
      </Card>

      {/* Optimizer transparency & provenance */}
      <OptimizerAndProvenanceSection
        quote={quote}
        optimizerConfig={optimizerConfig}
      />

      {/* Line-level & expandable unit allocation breakdown */}
      <LineAndUnitBreakdownSection
        currency={quote.currency}
        lines={quote.lines}
        applied={quote.trace.applied}
        categoryByLineId={quote.categoryByLineId}
      />

      {/* Applied & Rejected Promotion Trace */}
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <TraceAppliedSection
          applied={quote.trace.applied}
          currency={quote.currency}
          totalOrderSavingsMinor={quote.totalDiscountMinor}
          lines={quote.lines}
          snapshotRulesById={rulesById}
        />

        <TraceRejectedSection
          rejected={quote.trace.rejected}
          snapshotRulesById={rulesById}
        />
      </div>
    </div>
  );
}
