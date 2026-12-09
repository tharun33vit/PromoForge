import { useState } from "react";
import { ChevronDown, ChevronRight, Cpu, ShieldCheck } from "lucide-react";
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
import { formatIsoTimestamp, formatMinorCurrency } from "../../lib/utils/format";
import type { PersistedOptimizerConfig, TerminationReason } from "../../types/api";
import type { NormalizedQuoteDisplayModel } from "./pricingValidation";
import {
  OPTIMALITY_STATUS_EXPLANATIONS,
  TERMINATION_REASON_EXPLANATIONS,
} from "./traceHelpers";

export interface OptimizerAndProvenanceSectionProps {
  quote: NormalizedQuoteDisplayModel;
  optimizerConfig?: PersistedOptimizerConfig | null;
}

export function OptimizerAndProvenanceSection({
  quote,
  optimizerConfig,
}: OptimizerAndProvenanceSectionProps) {
  const [showTechnicalDetails, setShowTechnicalDetails] = useState(false);

  const opt = quote.optimization;
  const statusInfo = opt
    ? OPTIMALITY_STATUS_EXPLANATIONS[opt.optimality_status]
    : null;
  const terminationExplanation =
    TERMINATION_REASON_EXPLANATIONS[
      quote.terminationReason as TerminationReason
    ] ?? `Termination status: ${quote.terminationReason}`;

  return (
    <Card>
      <CardHeader>
        <div className="flex items-start gap-2.5">
          <Cpu
            aria-hidden="true"
            className="mt-0.5 h-4 w-4 shrink-0 text-blue-700"
          />
          <div>
            <div className="flex flex-wrap items-center gap-2">
              <CardTitle>Optimizer Decision &amp; Quote Provenance</CardTitle>
              {statusInfo ? (
                <Badge tone={statusInfo.tone} dot>
                  {statusInfo.headline}
                </Badge>
              ) : null}
            </div>
            <CardDescription>{terminationExplanation}</CardDescription>
          </div>
        </div>

        <Button
          size="sm"
          variant="secondary"
          aria-expanded={showTechnicalDetails}
          onClick={() => setShowTechnicalDetails((prev) => !prev)}
          leftIcon={
            showTechnicalDetails ? (
              <ChevronDown aria-hidden="true" className="h-3.5 w-3.5" />
            ) : (
              <ChevronRight aria-hidden="true" className="h-3.5 w-3.5" />
            )
          }
        >
          {showTechnicalDetails
            ? "Hide Technical Telemetry"
            : "Technical Telemetry & Provenance"}
        </Button>
      </CardHeader>

      <CardContent className="space-y-4">
        {statusInfo ? (
          <StatusBanner
            tone={
              statusInfo.isProvenOptimal
                ? "success"
                : "warning"
            }
            title={`${opt?.optimality_status} — ${statusInfo.headline}`}
            message={statusInfo.detail}
          />
        ) : null}

        <dl className="grid grid-cols-1 gap-4 text-xs sm:grid-cols-2 lg:grid-cols-4">
          <div>
            <dt className="font-medium text-slate-500">Nodes / Budget</dt>
            <dd className="mt-1 tabular-nums font-semibold text-slate-900">
              {opt ? `${opt.nodes_explored} / ${opt.search_budget}` : "—"}
            </dd>
          </div>
          <div>
            <dt className="font-medium text-slate-500">Search Elapsed Time</dt>
            <dd className="mt-1 tabular-nums text-slate-900">
              {opt && opt.elapsed_ms !== null
                ? `${opt.elapsed_ms.toFixed(2)} ms`
                : "—"}
            </dd>
          </div>
          <div>
            <dt className="font-medium text-slate-500">Termination Reason</dt>
            <dd className="mt-1 font-mono text-slate-900">
              {quote.terminationReason}
            </dd>
          </div>
          <div>
            <dt className="font-medium text-slate-500">Ruleset Version</dt>
            <dd className="mt-1 font-mono text-slate-900">
              {quote.ruleSetCode ? `${quote.ruleSetCode} · ` : ""}v
              {quote.ruleSetVersion}
            </dd>
          </div>
        </dl>

        {showTechnicalDetails ? (
          <div
            data-testid="technical-provenance-panel"
            className="space-y-4 rounded-md border border-slate-200 bg-slate-50/70 p-4"
          >
            <div>
              <div className="flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wide text-slate-600">
                <ShieldCheck aria-hidden="true" className="h-3.5 w-3.5 text-blue-700" />
                <span>Immutable Quote Provenance</span>
              </div>
              <dl className="mt-2.5 grid grid-cols-1 gap-3 text-xs sm:grid-cols-2 lg:grid-cols-3">
                <div>
                  <dt className="text-slate-500">Quote ID</dt>
                  <dd className="mt-0.5 break-all font-mono text-slate-900">
                    {quote.quoteId}
                  </dd>
                </div>
                <div>
                  <dt className="text-slate-500">Rule-Set Version ID</dt>
                  <dd className="mt-0.5 break-all font-mono text-slate-900">
                    {quote.ruleSetVersionId}
                  </dd>
                </div>
                <div>
                  <dt className="text-slate-500">Evaluation Timestamp</dt>
                  <dd className="mt-0.5 text-slate-900">
                    {formatIsoTimestamp(quote.evaluatedAt)}
                  </dd>
                </div>
                <div>
                  <dt className="text-slate-500">Stored Created At</dt>
                  <dd className="mt-0.5 text-slate-900">
                    {formatIsoTimestamp(quote.createdAt)}
                  </dd>
                </div>
                {quote.engineVersion ? (
                  <div>
                    <dt className="text-slate-500">Engine Version</dt>
                    <dd className="mt-0.5 font-mono text-slate-900">
                      {quote.engineVersion}
                    </dd>
                  </div>
                ) : null}
                {quote.engineBuildId ? (
                  <div>
                    <dt className="text-slate-500">Engine Build ID</dt>
                    <dd className="mt-0.5 break-all font-mono text-slate-900">
                      {quote.engineBuildId}
                    </dd>
                  </div>
                ) : null}
              </dl>
            </div>

            {opt ? (
              <div className="border-t border-slate-200 pt-3">
                <p className="text-xs font-semibold uppercase tracking-wide text-slate-600">
                  Branch-and-Bound Bounds &amp; Pruning Telemetry
                </p>
                <dl className="mt-2.5 grid grid-cols-1 gap-3 text-xs sm:grid-cols-2 lg:grid-cols-4">
                  <div>
                    <dt className="text-slate-500">Candidates Considered</dt>
                    <dd className="mt-0.5 tabular-nums font-medium text-slate-900">
                      {opt.candidates_considered}
                    </dd>
                  </div>
                  <div>
                    <dt className="text-slate-500">Pruned Branches</dt>
                    <dd className="mt-0.5 tabular-nums font-medium text-slate-900">
                      {opt.pruned_branches}
                    </dd>
                  </div>
                  <div>
                    <dt className="text-slate-500">Best Lower Bound</dt>
                    <dd className="mt-0.5 tabular-nums font-medium text-slate-900">
                      {opt.best_lower_bound_minor !== null
                        ? `${formatMinorCurrency(opt.best_lower_bound_minor, quote.currency)} (${opt.best_lower_bound_minor})`
                        : "—"}
                    </dd>
                  </div>
                  <div>
                    <dt className="text-slate-500">Optimality Gap</dt>
                    <dd className="mt-0.5 tabular-nums font-medium text-slate-900">
                      {opt.optimality_gap_minor !== null
                        ? `${formatMinorCurrency(opt.optimality_gap_minor, quote.currency)} (${opt.optimality_gap_minor})`
                        : "—"}
                    </dd>
                  </div>
                </dl>
              </div>
            ) : null}

            {optimizerConfig ? (
              <div className="border-t border-slate-200 pt-3">
                <p className="text-xs font-semibold uppercase tracking-wide text-slate-600">
                  Persisted Optimizer Configuration
                </p>
                <dl className="mt-2 grid grid-cols-2 gap-3 text-xs sm:grid-cols-4">
                  <div>
                    <dt className="text-slate-500">max_nodes</dt>
                    <dd className="font-mono text-slate-900">
                      {optimizerConfig.max_nodes}
                    </dd>
                  </div>
                  <div>
                    <dt className="text-slate-500">max_time_ms</dt>
                    <dd className="font-mono text-slate-900">
                      {optimizerConfig.max_time_ms ?? "null"}
                    </dd>
                  </div>
                  <div>
                    <dt className="text-slate-500">enable_decomposition</dt>
                    <dd className="font-mono text-slate-900">
                      {String(optimizerConfig.enable_decomposition)}
                    </dd>
                  </div>
                  <div>
                    <dt className="text-slate-500">max_total_candidates</dt>
                    <dd className="font-mono text-slate-900">
                      {optimizerConfig.max_total_candidates}
                    </dd>
                  </div>
                </dl>
              </div>
            ) : null}
          </div>
        ) : null}
      </CardContent>
    </Card>
  );
}
