import { XCircle } from "lucide-react";
import {
  Badge,
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "../../components/ui";
import type { PromotionRule, RejectedPromotion } from "../../types/api";
import { RULE_TYPE_LABELS } from "../rule-sets/ruleValidation";
import { mapRejectionReason } from "./traceHelpers";

export interface TraceRejectedSectionProps {
  rejected: RejectedPromotion[];
  snapshotRulesById: Record<string, PromotionRule>;
}

export function TraceRejectedSection({
  rejected,
  snapshotRulesById,
}: TraceRejectedSectionProps) {
  const mapped = rejected.map((entry) => ({
    entry,
    mapped: mapRejectionReason(entry.reason),
    ruleMeta: snapshotRulesById[entry.rule],
  }));

  const conflictCount = mapped.filter(
    (item) => item.mapped.category === "optimization_conflict"
  ).length;
  const ineligibleCount = mapped.filter(
    (item) => item.mapped.category === "ineligible"
  ).length;

  return (
    <Card>
      <CardHeader>
        <div className="flex items-start gap-2.5">
          <XCircle
            aria-hidden="true"
            className="mt-0.5 h-4 w-4 shrink-0 text-slate-400"
          />
          <div>
            <CardTitle>Rejected Candidates ({rejected.length})</CardTitle>
            <CardDescription>
              Distinguishes candidates that lost optimization/exclusivity
              selection from rules whose eligibility or cart conditions were not
              met.
            </CardDescription>
          </div>
        </div>

        {rejected.length > 0 ? (
          <div className="flex flex-wrap items-center gap-1.5">
            <Badge tone="info">{conflictCount} selection / conflict</Badge>
            <Badge tone="neutral">{ineligibleCount} ineligible / unmet</Badge>
          </div>
        ) : null}
      </CardHeader>

      <CardContent>
        {rejected.length === 0 ? (
          <p className="text-sm text-slate-500">
            No rejected candidate rules recorded in trace.
          </p>
        ) : (
          <div className="divide-y divide-slate-200">
            {mapped.map(({ entry, mapped: info, ruleMeta }, idx) => (
              <div
                key={`${entry.rule}-${idx}`}
                className="py-3.5 first:pt-0 last:pb-0"
              >
                <div className="flex flex-wrap items-start justify-between gap-2">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-mono text-xs font-semibold text-slate-900">
                      {entry.rule}
                    </span>
                    {ruleMeta ? (
                      <>
                        <span className="text-xs text-slate-700">
                          {ruleMeta.name}
                        </span>
                        <Badge tone="neutral">
                          {RULE_TYPE_LABELS[ruleMeta.rule_type]}
                        </Badge>
                        <Badge tone="neutral">
                          priority {ruleMeta.priority ?? 0}
                        </Badge>
                      </>
                    ) : null}
                  </div>

                  <div className="flex flex-wrap items-center gap-1.5">
                    <Badge tone={info.tone}>{info.categoryLabel}</Badge>
                    <code className="rounded border border-slate-200 bg-slate-50 px-2 py-0.5 font-mono text-[11px] text-slate-800">
                      {entry.reason}
                    </code>
                  </div>
                </div>

                <p className="mt-1.5 text-xs leading-5 text-slate-600">
                  {info.explanation}
                </p>
              </div>
            ))}
          </div>
        )}
      </CardContent>
    </Card>
  );
}
