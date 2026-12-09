import { useEffect, useMemo, useRef, useState } from "react";
import { Calculator, RefreshCw, SlidersHorizontal } from "lucide-react";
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
import { useRuleSetCatalog } from "../../hooks/useRuleSetCatalog";
import { ApiClient } from "../../lib/api";
import type {
  PersistedQuoteResponse,
  PricingQuoteResponse,
  PromotionRule,
  QuoteReplayResponse,
} from "../../types/api";
import { CartEditorSection } from "./CartEditorSection";
import {
  extractPricingApiError,
  normalizeQuoteForDisplay,
  validateAndBuildPricingRequest,
  type CartLineDraft,
  type PricingFormErrors,
} from "./pricingValidation";
import { QuoteLookupReplaySection } from "./QuoteLookupReplaySection";
import { QuoteResultSection } from "./QuoteResultSection";

export interface PricingSimulatorPageProps {
  client: ApiClient;
}

function createInitialLine(index: number = 1): CartLineDraft {
  return {
    uiKey: `row-${Date.now()}-${index}-${Math.random().toString(36).slice(2, 6)}`,
    lineId: `L${index}`,
    sku: "",
    category: "",
    quantityInput: "1",
    unitPriceInput: "10.00",
  };
}

export function PricingSimulatorPage({ client }: PricingSimulatorPageProps) {
  const {
    ruleSets,
    isLoading: isLoadingRuleSets,
    error: ruleSetsError,
    preferredRuleSetCode,
    reload: reloadRuleSets,
  } = useRuleSetCatalog(client);

  // Configuration form fields
  const [ruleSetCode, setRuleSetCode] = useState<string>("default");
  const [hasSelectedRuleSet, setHasSelectedRuleSet] = useState<boolean>(false);
  const [currency, setCurrency] = useState<string>("USD");
  const [hasEditedCurrency, setHasEditedCurrency] = useState<boolean>(false);
  const [customerId, setCustomerId] = useState<string>("cust-1");
  const [branchId, setBranchId] = useState<string>("");
  const [monthlyVisitCount, setMonthlyVisitCount] = useState<string>("1");
  const [showAdvanced, setShowAdvanced] = useState<boolean>(false);
  const [evaluatedAt, setEvaluatedAt] = useState<string>("");
  const [maxNodes, setMaxNodes] = useState<string>("");
  const [maxTimeMs, setMaxTimeMs] = useState<string>("");
  const [enableDecomposition, setEnableDecomposition] = useState<boolean>(true);

  // Cart lines state
  const nextLineCounterRef = useRef<number>(2);
  const [lines, setLines] = useState<CartLineDraft[]>(() => [
    createInitialLine(1),
  ]);
  const [formErrors, setFormErrors] = useState<PricingFormErrors>({
    lineErrors: {},
  });

  // Quote submission & lookup/replay state
  const [isCalculating, setIsCalculating] = useState<boolean>(false);
  const [isLookupBusy, setIsLookupBusy] = useState<boolean>(false);
  const [quoteError, setQuoteError] = useState<{
    title: string;
    message: string;
    details: string[];
  } | null>(null);
  const [lookupError, setLookupError] = useState<{
    title: string;
    message: string;
    details: string[];
  } | null>(null);

  const [liveQuote, setLiveQuote] = useState<PricingQuoteResponse | null>(null);
  const [liveLineCategories, setLiveLineCategories] = useState<
    Record<string, string>
  >({});
  const [persistedQuote, setPersistedQuote] =
    useState<PersistedQuoteResponse | null>(null);
  const [replayResponse, setReplayResponse] =
    useState<QuoteReplayResponse | null>(null);
  const [snapshotRulesCache, setSnapshotRulesCache] = useState<
    Record<string, PromotionRule[]>
  >({});

  const mountedRef = useRef(true);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  useEffect(() => {
    if (ruleSets.length === 0 || hasSelectedRuleSet) {
      return;
    }
    const preferred =
      ruleSets.find((rs) => rs.code === preferredRuleSetCode) ?? ruleSets[0];
    setRuleSetCode(preferred.code);
    if (!hasEditedCurrency) {
      setCurrency(preferred.currency);
    }
  }, [ruleSets, preferredRuleSetCode, hasSelectedRuleSet, hasEditedCurrency]);

  const selectedRuleSetObj = useMemo(
    () => ruleSets.find((rs) => rs.code === ruleSetCode) ?? null,
    [ruleSets, ruleSetCode]
  );

  const handleSelectRuleSet = (nextCode: string) => {
    setHasSelectedRuleSet(true);
    setRuleSetCode(nextCode);
    const found = ruleSets.find((rs) => rs.code === nextCode);
    if (found) {
      setCurrency(found.currency);
      setHasEditedCurrency(false);
    }
    setFormErrors((prev) => ({ ...prev, ruleSetCode: undefined, currency: undefined }));
  };

  const handleAddLine = () => {
    const idx = nextLineCounterRef.current++;
    setLines((prev) => [...prev, createInitialLine(idx)]);
    setFormErrors((prev) => ({ ...prev, cart: undefined }));
  };

  const handleRemoveLine = (uiKey: string) => {
    setLines((prev) => prev.filter((item) => item.uiKey !== uiKey));
  };

  const handleUpdateLine = (uiKey: string, patch: Partial<CartLineDraft>) => {
    setLines((prev) =>
      prev.map((item) => (item.uiKey === uiKey ? { ...item, ...patch } : item))
    );
    setFormErrors((prev) => {
      if (!prev.lineErrors[uiKey]) {
        return prev;
      }
      const nextLineErrors = { ...prev.lineErrors };
      delete nextLineErrors[uiKey];
      return { ...prev, lineErrors: nextLineErrors };
    });
  };

  const handleCalculateQuote = async () => {
    if (isCalculating) {
      return;
    }

    const validation = validateAndBuildPricingRequest({
      ruleSetCode,
      currency,
      customerId,
      branchId,
      monthlyVisitCount,
      evaluatedAt,
      maxNodes,
      maxTimeMs,
      enableDecomposition,
      lines,
    });
    setFormErrors(validation.errors);
    setQuoteError(null);

    if (!validation.isValid || !validation.payload) {
      return;
    }

    setIsCalculating(true);
    try {
      const response = await client.createPricingQuote(validation.payload);
      if (!mountedRef.current) {
        return;
      }
      const categoryMap = Object.fromEntries(
        validation.payload.cart.items.map((item) => [
          item.line_id,
          item.category,
        ])
      );
      setLiveQuote(response);
      setLiveLineCategories(categoryMap);
      setPersistedQuote(null);
      setReplayResponse(null);
      setLookupError(null);
    } catch (err) {
      if (mountedRef.current) {
        setQuoteError(extractPricingApiError(err));
      }
    } finally {
      if (mountedRef.current) {
        setIsCalculating(false);
      }
    }
  };

  const handleRetrieveQuote = async (quoteId: string) => {
    if (isLookupBusy) {
      return;
    }
    setIsLookupBusy(true);
    setLookupError(null);
    try {
      const retrieved = await client.getPersistedQuote(quoteId);
      if (mountedRef.current) {
        setPersistedQuote(retrieved);
        setLiveQuote(null);
        setReplayResponse(null);
      }
    } catch (err) {
      if (mountedRef.current) {
        setLookupError(extractPricingApiError(err));
      }
    } finally {
      if (mountedRef.current) {
        setIsLookupBusy(false);
      }
    }
  };

  const handleReplayQuote = async (quoteId: string) => {
    if (isLookupBusy) {
      return;
    }
    setIsLookupBusy(true);
    setLookupError(null);
    try {
      const replayed = await client.replayPersistedQuote(quoteId);
      if (mountedRef.current) {
        setReplayResponse(replayed);
      }
    } catch (err) {
      if (mountedRef.current) {
        setLookupError(extractPricingApiError(err));
      }
    } finally {
      if (mountedRef.current) {
        setIsLookupBusy(false);
      }
    }
  };

  const displayQuote = useMemo(
    () =>
      normalizeQuoteForDisplay({
        liveQuote,
        liveLineCategories,
        persistedQuote,
        replayResult: replayResponse,
      }),
    [liveQuote, liveLineCategories, persistedQuote, replayResponse]
  );

  // Best-effort read-only metadata enrichment from the exact immutable version snapshot
  const resolvedDisplayRuleSetCode = useMemo(() => {
    if (!displayQuote) {
      return null;
    }
    if (displayQuote.ruleSetCode) {
      return displayQuote.ruleSetCode;
    }
    const targetId =
      persistedQuote?.rule_set_id ?? replayResponse?.rule_set_id ?? null;
    if (!targetId) {
      return null;
    }
    return ruleSets.find((rs) => rs.id === targetId)?.code ?? null;
  }, [displayQuote, persistedQuote, replayResponse, ruleSets]);

  const snapshotCacheKey =
    resolvedDisplayRuleSetCode && displayQuote
      ? `${resolvedDisplayRuleSetCode}:${displayQuote.ruleSetVersion}`
      : null;

  useEffect(() => {
    if (
      !resolvedDisplayRuleSetCode ||
      !displayQuote ||
      !snapshotCacheKey ||
      snapshotRulesCache[snapshotCacheKey]
    ) {
      return;
    }
    let cancelled = false;
    void client
      .getRuleSetVersion(
        resolvedDisplayRuleSetCode,
        displayQuote.ruleSetVersion
      )
      .then((ver) => {
        if (!cancelled && mountedRef.current) {
          setSnapshotRulesCache((prev) => ({
            ...prev,
            [snapshotCacheKey]: ver.rules,
          }));
        }
      })
      .catch(() => {
        // Enrichment is optional; quote remains complete without version lookup
      });
    return () => {
      cancelled = true;
    };
  }, [
    client,
    displayQuote,
    resolvedDisplayRuleSetCode,
    snapshotCacheKey,
    snapshotRulesCache,
  ]);

  return (
    <div className="space-y-6">
      {/* Configuration panel */}
      <Card>
        <CardHeader>
          <div>
            <CardTitle>Simulation Configuration &amp; Customer Context</CardTitle>
            <CardDescription>
              Select an active published rule set, cart currency, and customer
              attributes evaluated by the promotion eligibility engine.
            </CardDescription>
          </div>

          <Button
            size="sm"
            variant="ghost"
            onClick={() => setShowAdvanced((prev) => !prev)}
            leftIcon={<SlidersHorizontal aria-hidden="true" className="h-3.5 w-3.5" />}
          >
            {showAdvanced ? "Hide Advanced Options" : "Advanced Options"}
          </Button>
        </CardHeader>

        <CardContent className="space-y-4">
          {ruleSetsError ? (
            <StatusBanner
              tone="warning"
              title="Rule-set list unavailable"
              message={`${ruleSetsError} You can still enter a known rule_set_code manually below.`}
              action={
                <Button
                  size="sm"
                  variant="secondary"
                  onClick={() => void reloadRuleSets()}
                  leftIcon={<RefreshCw aria-hidden="true" className="h-3.5 w-3.5" />}
                >
                  Reload
                </Button>
              }
            />
          ) : null}

          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-5">
            <FormField
              id="sim-ruleset"
              label="Rule Set"
              required
              error={formErrors.ruleSetCode}
              hint={
                selectedRuleSetObj
                  ? selectedRuleSetObj.active_version
                    ? `Active snapshot v${selectedRuleSetObj.active_version.active_version_number} (${selectedRuleSetObj.currency})`
                    : "Warning: Draft only — publish a version before pricing."
                  : "Logical rule-set code with an active published snapshot."
              }
              className="lg:col-span-2"
            >
              {ruleSets.length > 0 ? (
                <SelectInput
                  id="sim-ruleset"
                  value={ruleSetCode}
                  disabled={isCalculating || isLoadingRuleSets}
                  hasError={Boolean(formErrors.ruleSetCode)}
                  onChange={(e) => handleSelectRuleSet(e.target.value)}
                >
                  {ruleSets.map((rs) => (
                    <option key={rs.id} value={rs.code}>
                      {rs.code} — {rs.name} ({rs.currency}
                      {rs.active_version
                        ? `, v${rs.active_version.active_version_number}`
                        : ", draft only"}
                      )
                    </option>
                  ))}
                </SelectInput>
              ) : (
                <TextInput
                  id="sim-ruleset"
                  value={ruleSetCode}
                  disabled={isCalculating}
                  placeholder="default"
                  hasError={Boolean(formErrors.ruleSetCode)}
                  onChange={(e) => {
                    setHasSelectedRuleSet(true);
                    setRuleSetCode(e.target.value);
                    setFormErrors((prev) => ({
                      ...prev,
                      ruleSetCode: undefined,
                    }));
                  }}
                  className="font-mono text-xs"
                />
              )}
            </FormField>

            <FormField
              id="sim-currency"
              label="Cart Currency"
              required
              error={formErrors.currency}
              hint="Must match the selected rule set currency."
            >
              <TextInput
                id="sim-currency"
                value={currency}
                maxLength={3}
                disabled={isCalculating}
                hasError={Boolean(formErrors.currency)}
                onChange={(e) => {
                  setHasEditedCurrency(true);
                  setCurrency(e.target.value.toUpperCase());
                  setFormErrors((prev) => ({ ...prev, currency: undefined }));
                }}
                className="font-mono uppercase"
              />
            </FormField>

            <FormField
              id="sim-customer-id"
              label="Customer ID"
              required
              error={formErrors.customerId}
              hint="Used for 30-day claim lock lookups."
            >
              <TextInput
                id="sim-customer-id"
                value={customerId}
                maxLength={128}
                disabled={isCalculating}
                hasError={Boolean(formErrors.customerId)}
                onChange={(e) => {
                  setCustomerId(e.target.value);
                  setFormErrors((prev) => ({ ...prev, customerId: undefined }));
                }}
                className="font-mono text-xs"
              />
            </FormField>

            <FormField
              id="sim-visit-count"
              label="Monthly Visit Count"
              required
              error={formErrors.monthlyVisitCount}
              hint="Evaluated by nth_visit promotions (>= 1)."
            >
              <TextInput
                id="sim-visit-count"
                type="number"
                min={1}
                step={1}
                value={monthlyVisitCount}
                disabled={isCalculating}
                hasError={Boolean(formErrors.monthlyVisitCount)}
                onChange={(e) => {
                  setMonthlyVisitCount(e.target.value);
                  setFormErrors((prev) => ({
                    ...prev,
                    monthlyVisitCount: undefined,
                  }));
                }}
                className="tabular-nums"
              />
            </FormField>
          </div>

          {showAdvanced ? (
            <div className="grid grid-cols-1 gap-4 rounded-md border border-slate-200 bg-slate-50/70 p-4 sm:grid-cols-2 lg:grid-cols-4">
              <FormField
                id="sim-branch-id"
                label="Branch ID (optional)"
                error={formErrors.branchId}
                hint="Optional store/channel identifier."
              >
                <TextInput
                  id="sim-branch-id"
                  value={branchId}
                  maxLength={128}
                  disabled={isCalculating}
                  placeholder="None"
                  onChange={(e) => setBranchId(e.target.value)}
                  className="font-mono text-xs"
                />
              </FormField>

              <FormField
                id="sim-evaluated-at"
                label="Evaluated At (ISO, optional)"
                error={formErrors.evaluatedAt}
                hint="Overrides UTC evaluation timestamp for rule validity checks."
              >
                <TextInput
                  id="sim-evaluated-at"
                  value={evaluatedAt}
                  disabled={isCalculating}
                  placeholder="Server UTC now"
                  className="font-mono text-xs"
                  hasError={Boolean(formErrors.evaluatedAt)}
                  onChange={(e) => setEvaluatedAt(e.target.value)}
                />
              </FormField>

              <FormField
                id="sim-max-nodes"
                label="Max Optimizer Nodes"
                error={formErrors.maxNodes}
                hint="Optional cap (1–100000)."
              >
                <TextInput
                  id="sim-max-nodes"
                  type="number"
                  min={1}
                  max={100000}
                  value={maxNodes}
                  disabled={isCalculating}
                  placeholder="Server default"
                  hasError={Boolean(formErrors.maxNodes)}
                  onChange={(e) => setMaxNodes(e.target.value)}
                  className="tabular-nums"
                />
              </FormField>

              <div className="space-y-3">
                <FormField
                  id="sim-max-time-ms"
                  label="Max Time (ms)"
                  error={formErrors.maxTimeMs}
                  hint="Optional positive cap <= 5000 ms."
                >
                  <TextInput
                    id="sim-max-time-ms"
                    value={maxTimeMs}
                    disabled={isCalculating}
                    placeholder="None"
                    hasError={Boolean(formErrors.maxTimeMs)}
                    onChange={(e) => setMaxTimeMs(e.target.value)}
                    className="tabular-nums"
                  />
                </FormField>

                <label className="inline-flex items-center gap-2 text-xs font-medium text-slate-700">
                  <input
                    type="checkbox"
                    checked={enableDecomposition}
                    disabled={isCalculating}
                    onChange={(e) => setEnableDecomposition(e.target.checked)}
                    className="h-4 w-4 rounded border-slate-300 text-blue-700 focus:ring-blue-600"
                  />
                  <span>Enable component decomposition</span>
                </label>
              </div>
            </div>
          ) : null}
        </CardContent>
      </Card>

      {/* Cart editor */}
      <CartEditorSection
        currency={currency}
        lines={lines}
        lineErrors={formErrors.lineErrors}
        cartError={formErrors.cart}
        disabled={isCalculating}
        onAddLine={handleAddLine}
        onRemoveLine={handleRemoveLine}
        onUpdateLine={handleUpdateLine}
      />

      {/* Submit action & API errors */}
      <div className="space-y-3">
        {quoteError ? (
          <div className="space-y-1.5">
            <StatusBanner
              tone="error"
              title={quoteError.title}
              message={quoteError.message}
            />
            {quoteError.details.length > 0 ? (
              <ul className="list-disc pl-5 text-xs text-rose-700">
                {quoteError.details.map((msg) => (
                  <li key={msg}>{msg}</li>
                ))}
              </ul>
            ) : null}
          </div>
        ) : null}

        <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-slate-200 bg-white px-5 py-4 shadow-sm">
          <div className="flex flex-wrap items-center gap-2 text-xs text-slate-600">
            <Badge tone="neutral" className="font-mono">
              POST /api/v1/pricing/quote
            </Badge>
            <span>
              Exact optimal discount &amp; immutable quote persistence.
            </span>
          </div>

          <Button
            variant="primary"
            size="md"
            disabled={isCalculating}
            onClick={() => void handleCalculateQuote()}
            leftIcon={<Calculator aria-hidden="true" className="h-4 w-4" />}
          >
            {isCalculating ? "Calculating Quote…" : "Calculate Optimal Quote"}
          </Button>
        </div>
      </div>

      {/* Quote lookup & historical replay controls */}
      <QuoteLookupReplaySection
        activeQuoteId={displayQuote?.quoteId ?? null}
        isBusy={isLookupBusy || isCalculating}
        lookupError={lookupError}
        onRetrieveQuote={(quoteId) => void handleRetrieveQuote(quoteId)}
        onReplayQuote={(quoteId) => void handleReplayQuote(quoteId)}
      />

      {/* Active quote breakdown (newly computed, retrieved, or replayed) */}
      {displayQuote ? (
        <QuoteResultSection
          quote={
            resolvedDisplayRuleSetCode && !displayQuote.ruleSetCode
              ? { ...displayQuote, ruleSetCode: resolvedDisplayRuleSetCode }
              : displayQuote
          }
          replayResponse={replayResponse}
          optimizerConfig={persistedQuote?.optimizer_config ?? null}
          snapshotRules={
            snapshotCacheKey ? snapshotRulesCache[snapshotCacheKey] ?? null : null
          }
          isReplaying={isLookupBusy}
          onReplayQuote={(quoteId) => void handleReplayQuote(quoteId)}
        />
      ) : null}
    </div>
  );
}
