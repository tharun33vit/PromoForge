import { ArrowDown, ArrowUp, Plus, Trash2 } from "lucide-react";
import {
  Badge,
  Button,
  FormField,
  SelectInput,
  TextInput,
} from "../../components/ui";
import { formatMinorCurrency } from "../../lib/utils/format";
import type {
  BundleComponent,
  OrderReward,
  PromotionRule,
} from "../../types/api";
import {
  createDefaultRuleForType,
  RULE_TYPE_LABELS,
  type PromotionRuleType,
} from "./ruleValidation";

export interface PromotionRuleFormCardProps {
  rule: PromotionRule;
  index: number;
  totalRules: number;
  currency: string;
  errors?: string[];
  disabled?: boolean;
  onChange: (updated: PromotionRule) => void;
  onRemove: () => void;
  onMoveUp: () => void;
  onMoveDown: () => void;
}

function parseIntOrZero(raw: string, fallback: number = 0): number {
  const trimmed = raw.trim();
  if (!trimmed || !/^-?\d+$/.test(trimmed)) {
    return fallback;
  }
  return Number.parseInt(trimmed, 10);
}

function TargetsListEditor({
  idPrefix,
  label,
  targets,
  disabled,
  onChange,
}: {
  idPrefix: string;
  label: string;
  targets: string[];
  disabled: boolean;
  onChange: (nextTargets: string[]) => void;
}) {
  return (
    <div className="space-y-2">
      <div className="flex items-center justify-between">
        <span className="text-xs font-medium text-slate-700">
          {label} <span className="text-rose-600">*</span>
        </span>
        <Button
          size="sm"
          variant="ghost"
          disabled={disabled}
          onClick={() => onChange([...targets, ""])}
          leftIcon={<Plus aria-hidden="true" className="h-3.5 w-3.5" />}
        >
          Add Target
        </Button>
      </div>
      <div className="space-y-2">
        {targets.map((target, tIdx) => (
          <div key={`${idPrefix}-${tIdx}`} className="flex items-center gap-2">
            <TextInput
              aria-label={`${label} ${tIdx + 1}`}
              value={target}
              disabled={disabled}
              placeholder="SKU or category key"
              onChange={(e) => {
                const next = [...targets];
                next[tIdx] = e.target.value;
                onChange(next);
              }}
              className="font-mono text-xs"
            />
            <Button
              size="sm"
              variant="ghost"
              disabled={disabled || targets.length <= 1}
              aria-label={`Remove ${label} ${tIdx + 1}`}
              onClick={() => onChange(targets.filter((_, i) => i !== tIdx))}
            >
              <Trash2 aria-hidden="true" className="h-3.5 w-3.5 text-slate-500" />
            </Button>
          </div>
        ))}
      </div>
    </div>
  );
}

function OrderRewardFields({
  idPrefix,
  reward,
  currency,
  disabled,
  onChange,
}: {
  idPrefix: string;
  reward: OrderReward;
  currency: string;
  disabled: boolean;
  onChange: (reward: OrderReward) => void;
}) {
  return (
    <div className="grid grid-cols-1 gap-4 rounded-md border border-slate-200 bg-slate-50/60 p-3.5 sm:grid-cols-2">
      <FormField id={`${idPrefix}-reward-kind`} label="Reward Kind" required>
        <SelectInput
          id={`${idPrefix}-reward-kind`}
          value={reward.kind}
          disabled={disabled}
          onChange={(e) => {
            const nextKind = e.target.value as OrderReward["kind"];
            if (nextKind === reward.kind) {
              return;
            }
            if (nextKind === "percentage") {
              onChange({ kind: "percentage", percent_bps: 1000 });
            } else {
              onChange({ kind: "fixed", amount_minor: 500 });
            }
          }}
        >
          <option value="percentage">Percentage off order (bps)</option>
          <option value="fixed">Fixed minor-unit discount</option>
        </SelectInput>
      </FormField>

      {reward.kind === "percentage" ? (
        <FormField
          id={`${idPrefix}-reward-bps`}
          label="Reward Percent (bps)"
          required
          hint={`${(reward.percent_bps / 100).toFixed(2)}% (100 bps = 1%)`}
        >
          <TextInput
            id={`${idPrefix}-reward-bps`}
            type="number"
            min={1}
            max={10000}
            step={1}
            disabled={disabled}
            value={reward.percent_bps}
            onChange={(e) =>
              onChange({
                kind: "percentage",
                percent_bps: parseIntOrZero(e.target.value, 0),
              })
            }
            className="tabular-nums"
          />
        </FormField>
      ) : (
        <FormField
          id={`${idPrefix}-reward-minor`}
          label={`Reward Amount (${currency} minor units)`}
          required
          hint={`Equals ${formatMinorCurrency(reward.amount_minor, currency)}`}
        >
          <TextInput
            id={`${idPrefix}-reward-minor`}
            type="number"
            min={1}
            step={1}
            disabled={disabled}
            value={reward.amount_minor}
            onChange={(e) =>
              onChange({
                kind: "fixed",
                amount_minor: parseIntOrZero(e.target.value, 0),
              })
            }
            className="tabular-nums"
          />
        </FormField>
      )}
    </div>
  );
}

export function PromotionRuleFormCard({
  rule,
  index,
  totalRules,
  currency,
  errors,
  disabled = false,
  onChange,
  onRemove,
  onMoveUp,
  onMoveDown,
}: PromotionRuleFormCardProps) {
  const idPrefix = `rule-${index}`;

  const renderTypeSpecificFields = () => {
    switch (rule.rule_type) {
      case "percentage":
        return (
          <div className="space-y-4">
            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
              <FormField
                id={`${idPrefix}-pct-scope`}
                label="Target Scope"
                required
              >
                <SelectInput
                  id={`${idPrefix}-pct-scope`}
                  value={rule.target_scope}
                  disabled={disabled}
                  onChange={(e) =>
                    onChange({
                      ...rule,
                      target_scope: e.target.value as "item" | "category",
                    })
                  }
                >
                  <option value="item">item (SKU)</option>
                  <option value="category">category</option>
                </SelectInput>
              </FormField>

              <FormField
                id={`${idPrefix}-pct-bps`}
                label="Discount (percent_bps)"
                required
                hint={`${(rule.percent_bps / 100).toFixed(2)}% off matching units (1–10000)`}
              >
                <TextInput
                  id={`${idPrefix}-pct-bps`}
                  type="number"
                  min={1}
                  max={10000}
                  step={1}
                  disabled={disabled}
                  value={rule.percent_bps}
                  onChange={(e) =>
                    onChange({
                      ...rule,
                      percent_bps: parseIntOrZero(e.target.value, 0),
                    })
                  }
                  className="tabular-nums"
                />
              </FormField>
            </div>

            <TargetsListEditor
              idPrefix={idPrefix}
              label="Targets"
              targets={rule.targets}
              disabled={disabled}
              onChange={(nextTargets) =>
                onChange({ ...rule, targets: nextTargets })
              }
            />
          </div>
        );

      case "fixed":
        return (
          <div className="space-y-4">
            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
              <FormField
                id={`${idPrefix}-fixed-scope`}
                label="Target Scope"
                required
              >
                <SelectInput
                  id={`${idPrefix}-fixed-scope`}
                  value={rule.target_scope}
                  disabled={disabled}
                  onChange={(e) =>
                    onChange({
                      ...rule,
                      target_scope: e.target.value as "item" | "category",
                    })
                  }
                >
                  <option value="item">item (SKU)</option>
                  <option value="category">category</option>
                </SelectInput>
              </FormField>

              <FormField
                id={`${idPrefix}-fixed-minor`}
                label={`Discount Amount (${currency} minor units)`}
                required
                hint={`Equals ${formatMinorCurrency(rule.amount_minor, currency)}`}
              >
                <TextInput
                  id={`${idPrefix}-fixed-minor`}
                  type="number"
                  min={1}
                  step={1}
                  disabled={disabled}
                  value={rule.amount_minor}
                  onChange={(e) =>
                    onChange({
                      ...rule,
                      amount_minor: parseIntOrZero(e.target.value, 0),
                    })
                  }
                  className="tabular-nums"
                />
              </FormField>
            </div>

            <TargetsListEditor
              idPrefix={idPrefix}
              label="Targets"
              targets={rule.targets}
              disabled={disabled}
              onChange={(nextTargets) =>
                onChange({ ...rule, targets: nextTargets })
              }
            />
          </div>
        );

      case "buy_x_get_y":
        return (
          <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
            <div className="space-y-3 rounded-md border border-slate-200 bg-slate-50/50 p-3.5">
              <p className="text-xs font-semibold uppercase tracking-wide text-slate-600">
                Qualifying Buy Condition
              </p>
              <div className="grid grid-cols-2 gap-3">
                <FormField id={`${idPrefix}-buy-scope`} label="Buy Scope" required>
                  <SelectInput
                    id={`${idPrefix}-buy-scope`}
                    value={rule.buy_scope}
                    disabled={disabled}
                    onChange={(e) =>
                      onChange({
                        ...rule,
                        buy_scope: e.target.value as "item" | "category",
                      })
                    }
                  >
                    <option value="item">item</option>
                    <option value="category">category</option>
                  </SelectInput>
                </FormField>
                <FormField id={`${idPrefix}-buy-qty`} label="Buy Quantity" required>
                  <TextInput
                    id={`${idPrefix}-buy-qty`}
                    type="number"
                    min={1}
                    step={1}
                    disabled={disabled}
                    value={rule.buy_quantity}
                    onChange={(e) =>
                      onChange({
                        ...rule,
                        buy_quantity: parseIntOrZero(e.target.value, 0),
                      })
                    }
                    className="tabular-nums"
                  />
                </FormField>
              </div>
              <TargetsListEditor
                idPrefix={`${idPrefix}-buy`}
                label="Buy Targets"
                targets={rule.buy_targets}
                disabled={disabled}
                onChange={(next) => onChange({ ...rule, buy_targets: next })}
              />
            </div>

            <div className="space-y-3 rounded-md border border-slate-200 bg-slate-50/50 p-3.5">
              <p className="text-xs font-semibold uppercase tracking-wide text-slate-600">
                Free Get Reward
              </p>
              <div className="grid grid-cols-2 gap-3">
                <FormField id={`${idPrefix}-get-scope`} label="Get Scope" required>
                  <SelectInput
                    id={`${idPrefix}-get-scope`}
                    value={rule.get_scope}
                    disabled={disabled}
                    onChange={(e) =>
                      onChange({
                        ...rule,
                        get_scope: e.target.value as "item" | "category",
                      })
                    }
                  >
                    <option value="item">item</option>
                    <option value="category">category</option>
                  </SelectInput>
                </FormField>
                <FormField id={`${idPrefix}-get-qty`} label="Get Quantity" required>
                  <TextInput
                    id={`${idPrefix}-get-qty`}
                    type="number"
                    min={1}
                    step={1}
                    disabled={disabled}
                    value={rule.get_quantity}
                    onChange={(e) =>
                      onChange({
                        ...rule,
                        get_quantity: parseIntOrZero(e.target.value, 0),
                      })
                    }
                    className="tabular-nums"
                  />
                </FormField>
              </div>
              <TargetsListEditor
                idPrefix={`${idPrefix}-get`}
                label="Get Targets"
                targets={rule.get_targets}
                disabled={disabled}
                onChange={(next) => onChange({ ...rule, get_targets: next })}
              />
            </div>
          </div>
        );

      case "bundle_price": {
        const updateComponent = (cIdx: number, nextComp: BundleComponent) => {
          const next = [...rule.components];
          next[cIdx] = nextComp;
          onChange({ ...rule, components: next });
        };

        return (
          <div className="space-y-4">
            <FormField
              id={`${idPrefix}-bundle-minor`}
              label={`Bundle Total Price (${currency} minor units)`}
              required
              hint={`Equals ${formatMinorCurrency(rule.bundle_price_minor, currency)} total for matched bundle components`}
            >
              <TextInput
                id={`${idPrefix}-bundle-minor`}
                type="number"
                min={0}
                step={1}
                disabled={disabled}
                value={rule.bundle_price_minor}
                onChange={(e) =>
                  onChange({
                    ...rule,
                    bundle_price_minor: parseIntOrZero(e.target.value, 0),
                  })
                }
                className="max-w-xs tabular-nums"
              />
            </FormField>

            <div className="space-y-2">
              <div className="flex items-center justify-between">
                <span className="text-xs font-medium text-slate-700">
                  Bundle Components <span className="text-rose-600">*</span>
                </span>
                <Button
                  size="sm"
                  variant="ghost"
                  disabled={disabled}
                  onClick={() =>
                    onChange({
                      ...rule,
                      components: [
                        ...rule.components,
                        { target_scope: "item", target: "", quantity: 1 },
                      ],
                    })
                  }
                  leftIcon={<Plus aria-hidden="true" className="h-3.5 w-3.5" />}
                >
                  Add Component
                </Button>
              </div>

              <div className="space-y-2">
                {rule.components.map((comp, cIdx) => (
                  <div
                    key={`${idPrefix}-comp-${cIdx}`}
                    className="grid grid-cols-1 gap-2 rounded-md border border-slate-200 bg-slate-50/50 p-2.5 sm:grid-cols-12"
                  >
                    <div className="sm:col-span-3">
                      <SelectInput
                        aria-label={`Component ${cIdx + 1} scope`}
                        value={comp.target_scope}
                        disabled={disabled}
                        onChange={(e) =>
                          updateComponent(cIdx, {
                            ...comp,
                            target_scope: e.target.value as "item" | "category",
                          })
                        }
                      >
                        <option value="item">item</option>
                        <option value="category">category</option>
                      </SelectInput>
                    </div>
                    <div className="sm:col-span-5">
                      <TextInput
                        aria-label={`Component ${cIdx + 1} target`}
                        value={comp.target}
                        disabled={disabled}
                        placeholder="Target SKU or category"
                        className="font-mono text-xs"
                        onChange={(e) =>
                          updateComponent(cIdx, {
                            ...comp,
                            target: e.target.value,
                          })
                        }
                      />
                    </div>
                    <div className="sm:col-span-3">
                      <TextInput
                        aria-label={`Component ${cIdx + 1} quantity`}
                        type="number"
                        min={1}
                        step={1}
                        disabled={disabled}
                        value={comp.quantity}
                        onChange={(e) =>
                          updateComponent(cIdx, {
                            ...comp,
                            quantity: parseIntOrZero(e.target.value, 1),
                          })
                        }
                        className="tabular-nums"
                      />
                    </div>
                    <div className="flex items-center justify-end sm:col-span-1">
                      <Button
                        size="sm"
                        variant="ghost"
                        disabled={disabled || rule.components.length <= 1}
                        aria-label={`Remove component ${cIdx + 1}`}
                        onClick={() =>
                          onChange({
                            ...rule,
                            components: rule.components.filter(
                              (_, i) => i !== cIdx
                            ),
                          })
                        }
                      >
                        <Trash2
                          aria-hidden="true"
                          className="h-3.5 w-3.5 text-slate-500"
                        />
                      </Button>
                    </div>
                  </div>
                ))}
              </div>
            </div>
          </div>
        );
      }

      case "order_spend_threshold":
        return (
          <div className="space-y-4">
            <FormField
              id={`${idPrefix}-threshold-minor`}
              label={`Minimum Spend Threshold (${currency} minor units)`}
              required
              hint={`Minimum eligible order spend: ${formatMinorCurrency(rule.threshold_minor, currency)}`}
            >
              <TextInput
                id={`${idPrefix}-threshold-minor`}
                type="number"
                min={0}
                step={1}
                disabled={disabled}
                value={rule.threshold_minor}
                onChange={(e) =>
                  onChange({
                    ...rule,
                    threshold_minor: parseIntOrZero(e.target.value, 0),
                  })
                }
                className="max-w-xs tabular-nums"
              />
            </FormField>

            <OrderRewardFields
              idPrefix={idPrefix}
              reward={rule.reward}
              currency={currency}
              disabled={disabled}
              onChange={(nextReward) =>
                onChange({ ...rule, reward: nextReward })
              }
            />
          </div>
        );

      case "nth_visit":
        return (
          <div className="space-y-4">
            <FormField
              id={`${idPrefix}-nth-visit`}
              label="Qualifying Monthly Visit Number (nth_visit)"
              required
              hint="Customer monthly_visit_count required to unlock this reward (>= 1)."
            >
              <TextInput
                id={`${idPrefix}-nth-visit`}
                type="number"
                min={1}
                step={1}
                disabled={disabled}
                value={rule.nth_visit}
                onChange={(e) => {
                  const nextVisit = parseIntOrZero(e.target.value, 1);
                  const existingElig = rule.customer_eligibility;
                  onChange({
                    ...rule,
                    nth_visit: nextVisit,
                    customer_eligibility:
                      existingElig?.nth_visit_in_month != null
                        ? { ...existingElig, nth_visit_in_month: nextVisit }
                        : existingElig,
                  });
                }}
                className="max-w-xs tabular-nums"
              />
            </FormField>

            <OrderRewardFields
              idPrefix={idPrefix}
              reward={rule.reward}
              currency={currency}
              disabled={disabled}
              onChange={(nextReward) =>
                onChange({ ...rule, reward: nextReward })
              }
            />
          </div>
        );
    }
  };

  return (
    <div
      className="rounded-lg border border-slate-200 bg-white p-5 shadow-sm"
      data-testid={`rule-card-${index}`}
    >
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 pb-3.5">
        <div className="flex flex-wrap items-center gap-2.5">
          <Badge tone="info">#{index + 1}</Badge>
          <span className="font-mono text-sm font-semibold text-slate-900">
            {rule.rule_id || "(untitled rule)"}
          </span>
          <Badge tone="neutral">{RULE_TYPE_LABELS[rule.rule_type]}</Badge>
          {rule.validity?.active === false ? (
            <Badge tone="warning">Inactive</Badge>
          ) : null}
          {rule.customer_eligibility?.once_per_30_days ? (
            <Badge tone="info">30d Limit</Badge>
          ) : null}
        </div>

        <div className="flex items-center gap-1.5">
          <Button
            size="sm"
            variant="ghost"
            disabled={disabled || index === 0}
            aria-label={`Move rule ${index + 1} up`}
            onClick={onMoveUp}
          >
            <ArrowUp aria-hidden="true" className="h-3.5 w-3.5" />
          </Button>
          <Button
            size="sm"
            variant="ghost"
            disabled={disabled || index === totalRules - 1}
            aria-label={`Move rule ${index + 1} down`}
            onClick={onMoveDown}
          >
            <ArrowDown aria-hidden="true" className="h-3.5 w-3.5" />
          </Button>
          <Button
            size="sm"
            variant="ghost"
            disabled={disabled}
            aria-label={`Remove rule ${rule.rule_id || index + 1}`}
            onClick={onRemove}
          >
            <Trash2 aria-hidden="true" className="h-3.5 w-3.5 text-rose-600" />
          </Button>
        </div>
      </div>

      {errors && errors.length > 0 ? (
        <div
          role="alert"
          className="mt-4 rounded-md border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-xs text-rose-800"
        >
          <p className="font-semibold">Rule validation issues:</p>
          <ul className="mt-1 list-disc pl-4">
            {errors.map((err) => (
              <li key={err}>{err}</li>
            ))}
          </ul>
        </div>
      ) : null}

      <div className="mt-4 space-y-5">
        {/* Shared PromotionRuleBase identity & type discriminator */}
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
          <FormField id={`${idPrefix}-rule-type`} label="Promotion Type" required>
            <SelectInput
              id={`${idPrefix}-rule-type`}
              value={rule.rule_type}
              disabled={disabled}
              onChange={(e) => {
                const nextType = e.target.value as PromotionRuleType;
                if (nextType !== rule.rule_type) {
                  onChange(
                    createDefaultRuleForType(nextType, currency, index + 1, rule)
                  );
                }
              }}
            >
              {(Object.keys(RULE_TYPE_LABELS) as PromotionRuleType[]).map(
                (typeKey) => (
                  <option key={typeKey} value={typeKey}>
                    {RULE_TYPE_LABELS[typeKey]}
                  </option>
                )
              )}
            </SelectInput>
          </FormField>

          <FormField id={`${idPrefix}-rule-id`} label="Rule ID" required>
            <TextInput
              id={`${idPrefix}-rule-id`}
              value={rule.rule_id}
              disabled={disabled}
              onChange={(e) => onChange({ ...rule, rule_id: e.target.value })}
              className="font-mono text-xs"
            />
          </FormField>

          <FormField id={`${idPrefix}-name`} label="Rule Name" required>
            <TextInput
              id={`${idPrefix}-name`}
              value={rule.name}
              disabled={disabled}
              onChange={(e) => onChange({ ...rule, name: e.target.value })}
            />
          </FormField>

          <FormField
            id={`${idPrefix}-priority`}
            label="Priority"
            hint="Higher runs / sorts first"
          >
            <TextInput
              id={`${idPrefix}-priority`}
              type="number"
              step={1}
              disabled={disabled}
              value={rule.priority ?? 0}
              onChange={(e) =>
                onChange({
                  ...rule,
                  priority: parseIntOrZero(e.target.value, 0),
                })
              }
              className="tabular-nums"
            />
          </FormField>
        </div>

        {/* Discriminated type-specific body */}
        <div className="border-t border-slate-100 pt-4">
          {renderTypeSpecificFields()}
        </div>

        {/* Stacking, exclusivity, eligibility & validity */}
        <div className="grid grid-cols-1 gap-4 border-t border-slate-100 pt-4 sm:grid-cols-2 lg:grid-cols-4">
          <FormField
            id={`${idPrefix}-excl-group`}
            label="Exclusivity Group"
            hint="Optional group key; at most 1 non-stackable rule applies"
          >
            <TextInput
              id={`${idPrefix}-excl-group`}
              value={rule.exclusivity_group ?? ""}
              disabled={disabled}
              placeholder="None"
              onChange={(e) =>
                onChange({
                  ...rule,
                  exclusivity_group:
                    e.target.value.length > 0 ? e.target.value : null,
                })
              }
              className="font-mono text-xs"
            />
          </FormField>

          <FormField
            id={`${idPrefix}-elig-visit`}
            label="Monthly Visit Eligibility"
            hint="Optional nth_visit_in_month constraint"
          >
            <TextInput
              id={`${idPrefix}-elig-visit`}
              type="number"
              min={1}
              step={1}
              disabled={disabled}
              placeholder="Any visit"
              value={rule.customer_eligibility?.nth_visit_in_month ?? ""}
              onChange={(e) => {
                const raw = e.target.value.trim();
                onChange({
                  ...rule,
                  customer_eligibility: {
                    once_per_30_days:
                      rule.customer_eligibility?.once_per_30_days ?? false,
                    nth_visit_in_month:
                      raw.length > 0 ? parseIntOrZero(raw, 1) : null,
                  },
                });
              }}
              className="tabular-nums"
            />
          </FormField>

          <FormField id={`${idPrefix}-valid-from`} label="Valid From (ISO)">
            <TextInput
              id={`${idPrefix}-valid-from`}
              value={rule.validity?.valid_from ?? ""}
              disabled={disabled}
              placeholder="2026-01-01T00:00:00Z"
              className="font-mono text-xs"
              onChange={(e) =>
                onChange({
                  ...rule,
                  validity: {
                    active: rule.validity?.active ?? true,
                    valid_from: e.target.value.length > 0 ? e.target.value : null,
                    valid_until: rule.validity?.valid_until ?? null,
                  },
                })
              }
            />
          </FormField>

          <FormField id={`${idPrefix}-valid-until`} label="Valid Until (ISO)">
            <TextInput
              id={`${idPrefix}-valid-until`}
              value={rule.validity?.valid_until ?? ""}
              disabled={disabled}
              placeholder="2026-12-31T23:59:59Z"
              className="font-mono text-xs"
              onChange={(e) =>
                onChange({
                  ...rule,
                  validity: {
                    active: rule.validity?.active ?? true,
                    valid_from: rule.validity?.valid_from ?? null,
                    valid_until: e.target.value.length > 0 ? e.target.value : null,
                  },
                })
              }
            />
          </FormField>
        </div>

        <div className="flex flex-wrap items-center gap-6 pt-1 text-xs font-medium text-slate-700">
          <label className="inline-flex items-center gap-2">
            <input
              type="checkbox"
              disabled={disabled}
              checked={Boolean(rule.stackable)}
              onChange={(e) => onChange({ ...rule, stackable: e.target.checked })}
              className="h-4 w-4 rounded border-slate-300 text-blue-700 focus:ring-blue-600"
            />
            <span>Stackable</span>
          </label>

          <label className="inline-flex items-center gap-2">
            <input
              type="checkbox"
              disabled={disabled}
              checked={Boolean(rule.customer_eligibility?.once_per_30_days)}
              onChange={(e) =>
                onChange({
                  ...rule,
                  customer_eligibility: {
                    nth_visit_in_month:
                      rule.customer_eligibility?.nth_visit_in_month ?? null,
                    once_per_30_days: e.target.checked,
                  },
                })
              }
              className="h-4 w-4 rounded border-slate-300 text-blue-700 focus:ring-blue-600"
            />
            <span>Once per 30 days</span>
          </label>

          <label className="inline-flex items-center gap-2">
            <input
              type="checkbox"
              disabled={disabled}
              checked={rule.validity?.active ?? true}
              onChange={(e) =>
                onChange({
                  ...rule,
                  validity: {
                    active: e.target.checked,
                    valid_from: rule.validity?.valid_from ?? null,
                    valid_until: rule.validity?.valid_until ?? null,
                  },
                })
              }
              className="h-4 w-4 rounded border-slate-300 text-blue-700 focus:ring-blue-600"
            />
            <span>Rule active</span>
          </label>
        </div>
      </div>
    </div>
  );
}
