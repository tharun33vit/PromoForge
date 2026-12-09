import { useEffect } from "react";
import { Lock, X } from "lucide-react";
import { LoadingState } from "../../components/feedback/StateViews";
import { StatusBanner } from "../../components/feedback/StatusBanner";
import { Badge, Button } from "../../components/ui";
import { formatIsoTimestamp, formatMinorCurrency } from "../../lib/utils/format";
import type { PromotionRule, RuleSetVersionDetailResponse } from "../../types/api";
import { RULE_TYPE_LABELS } from "./ruleValidation";

export interface HistoricalVersionModalProps {
  isOpen: boolean;
  versionNumber: number | null;
  detail: RuleSetVersionDetailResponse | null;
  isLoading: boolean;
  error: string | null;
  onClose: () => void;
  onRetry: () => void;
  onRequestActivate?: (version: RuleSetVersionDetailResponse) => void;
}

function describeRuleDetails(rule: PromotionRule, currency: string): string {
  switch (rule.rule_type) {
    case "percentage":
      return `${(rule.percent_bps / 100).toFixed(2)}% (${rule.percent_bps} bps) on ${rule.target_scope}: ${rule.targets.join(", ")}`;
    case "fixed":
      return `${formatMinorCurrency(rule.amount_minor, currency)} (${rule.amount_minor} minor) on ${rule.target_scope}: ${rule.targets.join(", ")}`;
    case "buy_x_get_y":
      return `Buy ${rule.buy_quantity} (${rule.buy_scope}: ${rule.buy_targets.join(", ")}), get ${rule.get_quantity} free (${rule.get_scope}: ${rule.get_targets.join(", ")})`;
    case "bundle_price":
      return `Bundle price ${formatMinorCurrency(rule.bundle_price_minor, currency)} (${rule.bundle_price_minor} minor) for ${rule.components
        .map((c) => `${c.quantity}x ${c.target_scope}:${c.target}`)
        .join(" + ")}`;
    case "order_spend_threshold": {
      const rewardLabel =
        rule.reward.kind === "percentage"
          ? `${(rule.reward.percent_bps / 100).toFixed(2)}% (${rule.reward.percent_bps} bps)`
          : `${formatMinorCurrency(rule.reward.amount_minor, currency)} (${rule.reward.amount_minor} minor)`;
      return `Spend >= ${formatMinorCurrency(rule.threshold_minor, currency)} (${rule.threshold_minor} minor) -> ${rewardLabel}`;
    }
    case "nth_visit": {
      const rewardLabel =
        rule.reward.kind === "percentage"
          ? `${(rule.reward.percent_bps / 100).toFixed(2)}% (${rule.reward.percent_bps} bps)`
          : `${formatMinorCurrency(rule.reward.amount_minor, currency)} (${rule.reward.amount_minor} minor)`;
      return `Visit #${rule.nth_visit} in month -> ${rewardLabel}`;
    }
  }
}

export function HistoricalVersionModal({
  isOpen,
  versionNumber,
  detail,
  isLoading,
  error,
  onClose,
  onRetry,
  onRequestActivate,
}: HistoricalVersionModalProps) {
  useEffect(() => {
    if (!isOpen) {
      return;
    }
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        onClose();
      }
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [isOpen, onClose]);

  if (!isOpen) {
    return null;
  }

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center p-4">
      <div
        aria-hidden="true"
        onClick={onClose}
        className="fixed inset-0 bg-slate-900/50 backdrop-blur-[1px]"
      />
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="historical-version-title"
        className="relative z-10 flex max-h-[85vh] w-full max-w-3xl flex-col rounded-lg border border-slate-200 bg-white shadow-xl"
      >
        <div className="flex items-start justify-between gap-3 border-b border-slate-200 px-6 py-4">
          <div>
            <div className="flex flex-wrap items-center gap-2">
              <h2
                id="historical-version-title"
                className="text-base font-semibold text-slate-900"
              >
                Immutable Snapshot v{detail?.version_number ?? versionNumber ?? "?"}
              </h2>
              <Badge tone="neutral">
                <Lock aria-hidden="true" className="mr-1 inline h-3 w-3" />
                Read-only snapshot
              </Badge>
              {detail?.is_active ? (
                <Badge tone="success" dot>
                  Active Version
                </Badge>
              ) : null}
            </div>
            <p className="mt-0.5 text-xs text-slate-500">
              Published rule-set versions are cryptographically hashed (SHA-256)
              and cannot be edited.
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close snapshot viewer"
            className="rounded-md p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-700"
          >
            <X aria-hidden="true" className="h-4 w-4" />
          </button>
        </div>

        <div className="flex-1 overflow-y-auto px-6 py-5">
          {isLoading ? (
            <LoadingState label="Verifying SHA-256 and loading snapshot…" />
          ) : error ? (
            <StatusBanner
              tone="error"
              title="Failed to load historical version"
              message={error}
              action={
                <Button size="sm" variant="secondary" onClick={onRetry}>
                  Retry
                </Button>
              }
            />
          ) : detail ? (
            <div className="space-y-5">
              <dl className="grid grid-cols-1 gap-3 rounded-md border border-slate-200 bg-slate-50 p-4 text-xs sm:grid-cols-2">
                <div>
                  <dt className="font-medium text-slate-500">Version ID</dt>
                  <dd className="mt-0.5 font-mono text-slate-900">
                    {detail.version_id}
                  </dd>
                </div>
                <div>
                  <dt className="font-medium text-slate-500">
                    Created By / Timestamp
                  </dt>
                  <dd className="mt-0.5 text-slate-900">
                    {detail.created_by} · {formatIsoTimestamp(detail.created_at)}
                  </dd>
                </div>
                <div className="sm:col-span-2">
                  <dt className="font-medium text-slate-500">
                    Canonical SHA-256
                  </dt>
                  <dd className="mt-0.5 break-all font-mono text-[11px] text-slate-800">
                    {detail.content_sha256}
                  </dd>
                </div>
              </dl>

              <div className="space-y-3">
                <h3 className="text-xs font-semibold uppercase tracking-wide text-slate-500">
                  Snapshot Promotion Rules ({detail.rules.length})
                </h3>
                {detail.rules.length === 0 ? (
                  <p className="rounded-md border border-slate-200 bg-slate-50 p-4 text-sm text-slate-600">
                    This published version contains 0 promotion rules.
                  </p>
                ) : (
                  <div className="space-y-2.5">
                    {detail.rules.map((rule) => (
                      <div
                        key={rule.rule_id}
                        className="rounded-md border border-slate-200 bg-white p-3.5"
                      >
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <div className="flex flex-wrap items-center gap-2">
                            <span className="font-mono text-xs font-semibold text-slate-900">
                              {rule.rule_id}
                            </span>
                            <span className="text-sm font-medium text-slate-800">
                              {rule.name}
                            </span>
                          </div>
                          <div className="flex flex-wrap items-center gap-1.5">
                            <Badge tone="info">
                              {RULE_TYPE_LABELS[rule.rule_type]}
                            </Badge>
                            <Badge tone="neutral">
                              priority {rule.priority ?? 0}
                            </Badge>
                            {rule.stackable ? (
                              <Badge tone="success">stackable</Badge>
                            ) : (
                              <Badge tone="neutral">non-stackable</Badge>
                            )}
                            {rule.customer_eligibility?.once_per_30_days ? (
                              <Badge tone="warning">once_per_30_days</Badge>
                            ) : null}
                          </div>
                        </div>
                        <p className="mt-2 text-xs text-slate-600">
                          {describeRuleDetails(rule, detail.currency)}
                        </p>
                        {rule.exclusivity_group ? (
                          <p className="mt-1 text-[11px] text-slate-500">
                            Exclusivity group:{" "}
                            <span className="font-mono">
                              {rule.exclusivity_group}
                            </span>
                          </p>
                        ) : null}
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </div>
          ) : null}
        </div>

        <div className="flex flex-wrap items-center justify-between gap-3 border-t border-slate-200 px-6 py-3.5">
          <div>
            {detail && !detail.is_active && onRequestActivate ? (
              <Button
                size="sm"
                variant="primary"
                onClick={() => onRequestActivate(detail)}
              >
                Activate Version v{detail.version_number}
              </Button>
            ) : null}
          </div>
          <Button size="sm" variant="secondary" onClick={onClose}>
            Close
          </Button>
        </div>
      </div>
    </div>
  );
}
