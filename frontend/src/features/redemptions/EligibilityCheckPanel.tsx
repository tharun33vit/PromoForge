import { useEffect, useState, type FormEvent } from "react";
import { ShieldCheck } from "lucide-react";
import { StatusBanner } from "../../components/feedback/StatusBanner";
import {
  Badge,
  Button,
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
  FormField,
  SelectInput,
  TextInput,
} from "../../components/ui";
import { ApiClient } from "../../lib/api";
import type {
  RedemptionEligibilityResponse,
  RuleSetDetailResponse,
} from "../../types/api";
import {
  extractRedemptionApiError,
  validateEligibilityForm,
  type EligibilityFormErrors,
} from "./redemptionHelpers";

export interface EligibilityCheckPanelProps {
  client: ApiClient;
  ruleSets: RuleSetDetailResponse[];
  defaultRuleSetCode: string;
}

export function EligibilityCheckPanel({
  client,
  ruleSets,
  defaultRuleSetCode,
}: EligibilityCheckPanelProps) {
  const [ruleSetCode, setRuleSetCode] = useState<string>(defaultRuleSetCode);
  const [hasSelectedRuleSet, setHasSelectedRuleSet] = useState<boolean>(false);

  useEffect(() => {
    if (!hasSelectedRuleSet) {
      setRuleSetCode(defaultRuleSetCode);
    }
  }, [defaultRuleSetCode, hasSelectedRuleSet]);
  const [customerId, setCustomerId] = useState<string>("");
  const [ruleId, setRuleId] = useState<string>("");
  const [includeReserved, setIncludeReserved] = useState<boolean>(true);
  const [fieldErrors, setFieldErrors] = useState<EligibilityFormErrors>({});
  const [isChecking, setIsChecking] = useState<boolean>(false);
  const [result, setResult] = useState<RedemptionEligibilityResponse | null>(
    null
  );
  const [apiError, setApiError] = useState<{
    title: string;
    message: string;
    details: string[];
  } | null>(null);

  const handleSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (isChecking) {
      return;
    }

    const validation = validateEligibilityForm({
      ruleSetCode,
      customerId,
      ruleId,
    });
    setFieldErrors(validation.errors);
    setApiError(null);

    if (!validation.isValid) {
      return;
    }

    setIsChecking(true);
    setResult(null);
    try {
      const res = await client.checkRedemptionEligibility({
        rule_set_code: ruleSetCode.trim(),
        customer_id: customerId.trim(),
        rule_id: ruleId.trim().length > 0 ? ruleId.trim() : null,
        include_reserved: includeReserved,
      });
      setResult(res);
    } catch (err) {
      setApiError(extractRedemptionApiError(err));
    } finally {
      setIsChecking(false);
    }
  };

  return (
    <Card>
      <CardHeader>
        <div className="flex items-start gap-2.5">
          <ShieldCheck
            aria-hidden="true"
            className="mt-0.5 h-4 w-4 shrink-0 text-blue-700"
          />
          <div>
            <CardTitle>Check Customer Eligibility</CardTitle>
            <CardDescription>
              Read-only check via GET /api/v1/redemptions/eligibility. Validates
              once_per_30_days rule existence when Rule ID is supplied.
            </CardDescription>
          </div>
        </div>
      </CardHeader>

      <CardContent className="space-y-4">
        <form onSubmit={(e) => void handleSubmit(e)} noValidate className="space-y-4">
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
            <FormField
              id="elig-ruleset"
              label="Rule-Set Code"
              required
              error={fieldErrors.ruleSetCode}
            >
              {ruleSets.length > 0 ? (
                <SelectInput
                  id="elig-ruleset"
                  value={ruleSetCode}
                  disabled={isChecking}
                  hasError={Boolean(fieldErrors.ruleSetCode)}
                  onChange={(e) => {
                    setHasSelectedRuleSet(true);
                    setRuleSetCode(e.target.value);
                    setFieldErrors((prev) => ({
                      ...prev,
                      ruleSetCode: undefined,
                    }));
                  }}
                >
                  {ruleSets.map((rs) => (
                    <option key={rs.id} value={rs.code}>
                      {rs.code} — {rs.name}
                    </option>
                  ))}
                </SelectInput>
              ) : (
                <TextInput
                  id="elig-ruleset"
                  value={ruleSetCode}
                  disabled={isChecking}
                  hasError={Boolean(fieldErrors.ruleSetCode)}
                  onChange={(e) => {
                    setHasSelectedRuleSet(true);
                    setRuleSetCode(e.target.value);
                    setFieldErrors((prev) => ({
                      ...prev,
                      ruleSetCode: undefined,
                    }));
                  }}
                  className="font-mono text-xs"
                />
              )}
            </FormField>

            <FormField
              id="elig-customer-id"
              label="Customer ID"
              required
              error={fieldErrors.customerId}
            >
              <TextInput
                id="elig-customer-id"
                value={customerId}
                disabled={isChecking}
                placeholder="e.g. cust-123"
                hasError={Boolean(fieldErrors.customerId)}
                onChange={(e) => {
                  setCustomerId(e.target.value);
                  setFieldErrors((prev) => ({
                    ...prev,
                    customerId: undefined,
                  }));
                }}
                className="font-mono text-xs"
              />
            </FormField>

            <FormField
              id="elig-rule-id"
              label="Rule ID (optional)"
              hint="Checks active published snapshot & once_per_30_days when specified."
              error={fieldErrors.ruleId}
            >
              <TextInput
                id="elig-rule-id"
                value={ruleId}
                disabled={isChecking}
                placeholder="e.g. PROMO30"
                hasError={Boolean(fieldErrors.ruleId)}
                onChange={(e) => {
                  setRuleId(e.target.value);
                  setFieldErrors((prev) => ({ ...prev, ruleId: undefined }));
                }}
                className="font-mono text-xs"
              />
            </FormField>
          </div>

          <div className="flex flex-wrap items-center justify-between gap-3">
            <label className="inline-flex items-center gap-2 text-xs font-medium text-slate-700">
              <input
                type="checkbox"
                checked={includeReserved}
                disabled={isChecking}
                onChange={(e) => setIncludeReserved(e.target.checked)}
                className="h-4 w-4 rounded border-slate-300 text-blue-700 focus:ring-blue-600"
              />
              <span>Include active RESERVED holds</span>
            </label>

            <Button type="submit" variant="primary" size="md" disabled={isChecking}>
              {isChecking ? "Checking Eligibility…" : "Check Eligibility"}
            </Button>
          </div>
        </form>

        {apiError ? (
          <div className="space-y-1.5">
            <StatusBanner
              tone="error"
              title={apiError.title}
              message={apiError.message}
            />
            {apiError.details.length > 0 ? (
              <ul className="list-disc pl-5 text-xs text-rose-700">
                {apiError.details.map((msg) => (
                  <li key={msg}>{msg}</li>
                ))}
              </ul>
            ) : null}
          </div>
        ) : null}

        {result ? (
          <div
            data-testid="eligibility-result-box"
            className="rounded-md border border-slate-200 bg-slate-50/70 p-4 space-y-3"
          >
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex flex-wrap items-center gap-2">
                {result.eligible ? (
                  <Badge tone="success" dot>
                    Eligible
                  </Badge>
                ) : (
                  <Badge tone="error" dot>
                    Ineligible (Active 30-Day Lock)
                  </Badge>
                )}
                <span className="font-mono text-xs text-slate-700">
                  {result.rule_set_code} · customer {result.customer_id}
                  {result.rule_id ? ` · rule ${result.rule_id}` : ""}
                </span>
              </div>
            </div>

            <p className="text-xs leading-5 text-slate-600">
              {result.rule_id
                ? result.eligible
                  ? `Customer '${result.customer_id}' does not hold an active claim for '${result.rule_id}' in rule set '${result.rule_set_code}'. Note: eligibility checks do not reserve a claim.`
                  : `Customer '${result.customer_id}' already has an active 30-day claim blocking '${result.rule_id}'.`
                : result.active_redeemed_rule_ids.length === 0
                  ? `Customer '${result.customer_id}' currently has no active 30-day claims in rule set '${result.rule_set_code}'.`
                  : `Customer '${result.customer_id}' holds active locks for ${result.active_redeemed_rule_ids.length} rule(s).`}
            </p>

            <div>
              <p className="text-[11px] font-medium uppercase tracking-wide text-slate-500">
                Active Redeemed Rule IDs ({result.active_redeemed_rule_ids.length})
              </p>
              {result.active_redeemed_rule_ids.length === 0 ? (
                <p className="mt-1 text-xs text-slate-500">None</p>
              ) : (
                <div className="mt-1.5 flex flex-wrap gap-1.5">
                  {result.active_redeemed_rule_ids.map((id) => (
                    <Badge key={id} tone="warning" className="font-mono">
                      {id}
                    </Badge>
                  ))}
                </div>
              )}
            </div>
          </div>
        ) : null}
      </CardContent>
    </Card>
  );
}
