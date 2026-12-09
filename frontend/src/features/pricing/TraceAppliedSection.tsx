import { useState } from "react";
import { CheckCircle2, ChevronDown, ChevronRight } from "lucide-react";
import {
  Badge,
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "../../components/ui";
import { formatMinorCurrency } from "../../lib/utils/format";
import type {
  AppliedPromotion,
  LinePricingBreakdown,
  PromotionRule,
} from "../../types/api";
import { RULE_TYPE_LABELS } from "../rule-sets/ruleValidation";
import { resolveAffectedLineIds } from "./traceHelpers";

export interface TraceAppliedSectionProps {
  applied: AppliedPromotion[];
  currency: string;
  totalOrderSavingsMinor: number;
  lines: LinePricingBreakdown[];
  snapshotRulesById: Record<string, PromotionRule>;
}

export function TraceAppliedSection({
  applied,
  currency,
  totalOrderSavingsMinor,
  lines,
  snapshotRulesById,
}: TraceAppliedSectionProps) {
  const [expandedRules, setExpandedRules] = useState<Record<string, boolean>>({});

  const toggleRule = (key: string) => {
    setExpandedRules((prev) => ({ ...prev, [key]: !prev[key] }));
  };

  return (
    <Card>
      <CardHeader>
        <div className="flex items-start gap-2.5">
          <CheckCircle2
            aria-hidden="true"
            className="mt-0.5 h-4 w-4 shrink-0 text-emerald-600"
          />
          <div>
            <CardTitle>Applied Promotions ({applied.length})</CardTitle>
            <CardDescription>
              Each rule lists its explicitly attributed savings (note: order-wide
              total savings is{" "}
              <span className="font-mono font-medium text-slate-700">
                {formatMinorCurrency(totalOrderSavingsMinor, currency)}
              </span>
              ; stackable rules act sequentially on remaining payable totals).
            </CardDescription>
          </div>
        </div>
      </CardHeader>

      <CardContent>
        {applied.length === 0 ? (
          <p className="text-sm text-slate-500">
            No promotions applied to this cart.
          </p>
        ) : (
          <div className="divide-y divide-slate-200">
            {applied.map((entry, idx) => {
              const rowKey = `${entry.rule}-${idx}`;
              const isExpanded = Boolean(expandedRules[rowKey]);
              const ruleMeta = snapshotRulesById[entry.rule];
              const affectedLines = resolveAffectedLineIds(entry.units, lines);

              return (
                <div key={rowKey} className="py-3.5 first:pt-0 last:pb-0">
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div className="min-w-0 space-y-1.5">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="font-mono text-xs font-semibold text-slate-900">
                          {entry.rule}
                        </span>
                        {ruleMeta ? (
                          <>
                            <span className="text-xs font-medium text-slate-700">
                              {ruleMeta.name}
                            </span>
                            <Badge tone="info">
                              {RULE_TYPE_LABELS[ruleMeta.rule_type]}
                            </Badge>
                            <Badge tone="neutral">
                              priority {ruleMeta.priority ?? 0}
                            </Badge>
                            {ruleMeta.stackable ? (
                              <Badge tone="success">stackable</Badge>
                            ) : null}
                          </>
                        ) : null}
                      </div>

                      <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-slate-600">
                        <span>
                          Affected units:{" "}
                          <strong className="tabular-nums text-slate-800">
                            {entry.units.length}
                          </strong>
                        </span>
                        <span>
                          Affected lines:{" "}
                          <span className="font-mono text-slate-800">
                            {affectedLines.length > 0
                              ? affectedLines.join(", ")
                              : "None"}
                          </span>
                        </span>
                      </div>
                    </div>

                    <div className="flex shrink-0 items-center gap-2">
                      <Badge tone="success" className="tabular-nums px-3 py-1">
                        −{formatMinorCurrency(entry.saving, currency)} (
                        {entry.saving} minor)
                      </Badge>

                      {entry.units.length > 0 ? (
                        <button
                          type="button"
                          onClick={() => toggleRule(rowKey)}
                          aria-expanded={isExpanded}
                          aria-label={`Toggle affected units for ${entry.rule}`}
                          className="inline-flex items-center gap-1 rounded border border-slate-200 bg-slate-50 px-2 py-1 text-[11px] font-medium text-slate-700 hover:bg-slate-100"
                        >
                          {isExpanded ? (
                            <ChevronDown aria-hidden="true" className="h-3.5 w-3.5" />
                          ) : (
                            <ChevronRight aria-hidden="true" className="h-3.5 w-3.5" />
                          )}
                          <span>Units</span>
                        </button>
                      ) : null}
                    </div>
                  </div>

                  {isExpanded && entry.units.length > 0 ? (
                    <div className="mt-2.5 rounded-md border border-slate-200 bg-slate-50 p-3">
                      <p className="text-[11px] font-medium uppercase tracking-wide text-slate-500">
                        Attributed Unit Identifiers ({entry.units.length})
                      </p>
                      <div className="mt-1.5 flex flex-wrap gap-1.5">
                        {entry.units.map((unitId) => (
                          <code
                            key={unitId}
                            className="rounded border border-slate-200 bg-white px-2 py-0.5 font-mono text-[11px] text-slate-800"
                          >
                            {unitId}
                          </code>
                        ))}
                      </div>
                    </div>
                  ) : null}
                </div>
              );
            })}
          </div>
        )}
      </CardContent>
    </Card>
  );
}
