import { useEffect, useState, type FormEvent } from "react";
import { ArrowRight, TicketCheck } from "lucide-react";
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
import { formatIsoTimestamp } from "../../lib/utils/format";
import type { RedemptionResponse, RuleSetDetailResponse } from "../../types/api";
import {
  extractRedemptionApiError,
  validateAndBuildReservePayload,
  type ReserveFormErrors,
} from "./redemptionHelpers";

export interface ReserveRedemptionPanelProps {
  client: ApiClient;
  ruleSets: RuleSetDetailResponse[];
  defaultRuleSetCode: string;
  onInspectRedemption: (redemption: RedemptionResponse) => void;
}

export function ReserveRedemptionPanel({
  client,
  ruleSets,
  defaultRuleSetCode,
  onInspectRedemption,
}: ReserveRedemptionPanelProps) {
  const [ruleSetCode, setRuleSetCode] = useState<string>(defaultRuleSetCode);
  const [hasSelectedRuleSet, setHasSelectedRuleSet] = useState<boolean>(false);

  useEffect(() => {
    if (!hasSelectedRuleSet) {
      setRuleSetCode(defaultRuleSetCode);
    }
  }, [defaultRuleSetCode, hasSelectedRuleSet]);
  const [customerId, setCustomerId] = useState<string>("");
  const [ruleId, setRuleId] = useState<string>("");
  const [branchId, setBranchId] = useState<string>("");
  const [quoteId, setQuoteId] = useState<string>("");
  const [ttlSeconds, setTtlSeconds] = useState<string>("");
  const [fieldErrors, setFieldErrors] = useState<ReserveFormErrors>({});
  const [isReserving, setIsReserving] = useState<boolean>(false);
  const [createdHold, setCreatedHold] = useState<RedemptionResponse | null>(
    null
  );
  const [apiError, setApiError] = useState<{
    title: string;
    message: string;
    details: string[];
  } | null>(null);

  const handleSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (isReserving) {
      return;
    }

    const validation = validateAndBuildReservePayload({
      ruleSetCode,
      customerId,
      ruleId,
      branchId,
      quoteId,
      ttlSeconds,
    });
    setFieldErrors(validation.errors);
    setApiError(null);

    if (!validation.isValid || !validation.payload) {
      return;
    }

    setIsReserving(true);
    setCreatedHold(null);
    try {
      const created = await client.reserveRedemption(validation.payload);
      setCreatedHold(created);
    } catch (err) {
      setApiError(extractRedemptionApiError(err));
    } finally {
      setIsReserving(false);
    }
  };

  return (
    <Card>
      <CardHeader>
        <div className="flex items-start gap-2.5">
          <TicketCheck
            aria-hidden="true"
            className="mt-0.5 h-4 w-4 shrink-0 text-blue-700"
          />
          <div>
            <CardTitle>Reserve Redemption Hold</CardTitle>
            <CardDescription>
              Acquire a short-TTL RESERVED claim via POST
              /api/v1/redemptions/reserve. order_id is excluded until
              explicit confirmation.
            </CardDescription>
          </div>
        </div>
      </CardHeader>

      <CardContent className="space-y-4">
        <form onSubmit={(e) => void handleSubmit(e)} noValidate className="space-y-4">
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3">
            <FormField
              id="res-ruleset"
              label="Rule-Set Code"
              required
              error={fieldErrors.ruleSetCode}
            >
              {ruleSets.length > 0 ? (
                <SelectInput
                  id="res-ruleset"
                  value={ruleSetCode}
                  disabled={isReserving}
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
                  id="res-ruleset"
                  value={ruleSetCode}
                  disabled={isReserving}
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
              id="res-customer-id"
              label="Customer ID"
              required
              error={fieldErrors.customerId}
            >
              <TextInput
                id="res-customer-id"
                value={customerId}
                disabled={isReserving}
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
              id="res-rule-id"
              label="Rule ID"
              required
              hint="Must have once_per_30_days enabled."
              error={fieldErrors.ruleId}
            >
              <TextInput
                id="res-rule-id"
                value={ruleId}
                disabled={isReserving}
                placeholder="e.g. PROMO30"
                hasError={Boolean(fieldErrors.ruleId)}
                onChange={(e) => {
                  setRuleId(e.target.value);
                  setFieldErrors((prev) => ({ ...prev, ruleId: undefined }));
                }}
                className="font-mono text-xs"
              />
            </FormField>

            <FormField
              id="res-ttl-seconds"
              label="TTL Seconds (optional)"
              hint="1–86400 seconds (uses server default when empty)."
              error={fieldErrors.ttlSeconds}
            >
              <TextInput
                id="res-ttl-seconds"
                type="number"
                min={1}
                max={86400}
                step={1}
                value={ttlSeconds}
                disabled={isReserving}
                placeholder="Server default"
                hasError={Boolean(fieldErrors.ttlSeconds)}
                onChange={(e) => {
                  setTtlSeconds(e.target.value);
                  setFieldErrors((prev) => ({
                    ...prev,
                    ttlSeconds: undefined,
                  }));
                }}
                className="tabular-nums text-xs"
              />
            </FormField>

            <FormField
              id="res-quote-id"
              label="Quote ID (optional UUID)"
              hint="Verifies quote customer & rule-set match."
              error={fieldErrors.quoteId}
            >
              <TextInput
                id="res-quote-id"
                value={quoteId}
                disabled={isReserving}
                placeholder="Optional quote UUID"
                hasError={Boolean(fieldErrors.quoteId)}
                onChange={(e) => {
                  setQuoteId(e.target.value);
                  setFieldErrors((prev) => ({ ...prev, quoteId: undefined }));
                }}
                className="font-mono text-xs"
              />
            </FormField>

            <FormField
              id="res-branch-id"
              label="Branch ID (optional)"
              error={fieldErrors.branchId}
            >
              <TextInput
                id="res-branch-id"
                value={branchId}
                disabled={isReserving}
                placeholder="Optional store/branch"
                hasError={Boolean(fieldErrors.branchId)}
                onChange={(e) => {
                  setBranchId(e.target.value);
                  setFieldErrors((prev) => ({ ...prev, branchId: undefined }));
                }}
                className="font-mono text-xs"
              />
            </FormField>
          </div>

          <div className="flex justify-end">
            <Button type="submit" variant="primary" size="md" disabled={isReserving}>
              {isReserving ? "Reserving Hold…" : "Reserve Redemption Hold"}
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

        {createdHold ? (
          <div
            data-testid="created-reservation-box"
            className="rounded-md border border-blue-200 bg-blue-50/50 p-4 space-y-3"
          >
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex flex-wrap items-center gap-2">
                <Badge tone="info" dot>
                  {createdHold.status}
                </Badge>
                <span className="text-xs font-semibold text-slate-900">
                  Reservation Hold Created
                </span>
              </div>

              <Button
                size="sm"
                variant="secondary"
                onClick={() => onInspectRedemption(createdHold)}
              >
                <span>Inspect Created Hold</span>
                <ArrowRight aria-hidden="true" className="h-3.5 w-3.5" />
              </Button>
            </div>

            <dl className="grid grid-cols-1 gap-2 text-xs sm:grid-cols-3">
              <div>
                <dt className="text-slate-500">Redemption ID</dt>
                <dd className="mt-0.5 break-all font-mono text-slate-900">
                  {createdHold.redemption_id}
                </dd>
              </div>
              <div>
                <dt className="text-slate-500">Expires At (TTL {createdHold.ttl_seconds}s)</dt>
                <dd className="mt-0.5 text-slate-900">
                  {formatIsoTimestamp(createdHold.expires_at)}
                </dd>
              </div>
              <div>
                <dt className="text-slate-500">30-Day Window Until</dt>
                <dd className="mt-0.5 text-slate-900">
                  {formatIsoTimestamp(createdHold.active_until)}
                </dd>
              </div>
            </dl>
          </div>
        ) : null}
      </CardContent>
    </Card>
  );
}
