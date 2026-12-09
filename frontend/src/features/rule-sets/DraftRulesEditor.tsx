import { useEffect, useMemo, useState } from "react";
import { Plus, RotateCcw, Save } from "lucide-react";
import { EmptyState } from "../../components/feedback/StateViews";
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
import { ApiClient, isApiError } from "../../lib/api";
import type { PromotionRule, RuleSetDetailResponse } from "../../types/api";
import { PromotionRuleFormCard } from "./PromotionRuleFormCard";
import {
  createDefaultRuleForType,
  formatBackendApiErrorDetails,
  RULE_TYPE_LABELS,
  sanitizeRuleForPayload,
  validateDraftEditor,
  type PromotionRuleType,
} from "./ruleValidation";

export interface DraftRulesEditorProps {
  client: ApiClient;
  ruleSet: RuleSetDetailResponse;
  onDirtyChange: (isDirty: boolean) => void;
  onSaved: (updated: RuleSetDetailResponse) => void;
  onReloadLatest: () => Promise<void>;
}

export function DraftRulesEditor({
  client,
  ruleSet,
  onDirtyChange,
  onSaved,
  onReloadLatest,
}: DraftRulesEditorProps) {
  const [draftName, setDraftName] = useState<string>(ruleSet.name);
  const [draftRules, setDraftRules] = useState<PromotionRule[]>(ruleSet.draft_rules);
  const [newRuleType, setNewRuleType] = useState<PromotionRuleType>("percentage");
  const [isSaving, setIsSaving] = useState<boolean>(false);
  const [hasValidatedSubmit, setHasValidatedSubmit] = useState<boolean>(false);
  const [saveSuccessMsg, setSaveSuccessMsg] = useState<string | null>(null);
  const [saveError, setSaveError] = useState<{
    isConflict: boolean;
    title: string;
    message: string;
    details: string[];
  } | null>(null);

  // Sync local buffer whenever persisted revision or rule-set identity updates
  useEffect(() => {
    setDraftName(ruleSet.name);
    setDraftRules(ruleSet.draft_rules);
    setHasValidatedSubmit(false);
    setSaveError(null);
  }, [ruleSet.id, ruleSet.draft_revision, ruleSet.name, ruleSet.draft_rules]);

  const isDirty = useMemo(() => {
    if (draftName.trim() !== ruleSet.name) {
      return true;
    }
    return JSON.stringify(draftRules) !== JSON.stringify(ruleSet.draft_rules);
  }, [draftName, draftRules, ruleSet.name, ruleSet.draft_rules]);

  useEffect(() => {
    onDirtyChange(isDirty);
  }, [isDirty, onDirtyChange]);

  const validation = useMemo(
    () =>
      validateDraftEditor({
        name: draftName,
        currency: ruleSet.currency,
        rules: draftRules,
      }),
    [draftName, ruleSet.currency, draftRules]
  );

  const handleAddRule = () => {
    const nextIdx = draftRules.length + 1;
    const candidate = createDefaultRuleForType(
      newRuleType,
      ruleSet.currency,
      nextIdx
    );
    const existingIds = new Set(draftRules.map((r) => r.rule_id.trim()));
    let suffix = nextIdx;
    let uniqueId = candidate.rule_id;
    while (existingIds.has(uniqueId)) {
      suffix += 1;
      uniqueId = `RULE_${suffix}`;
    }
    setDraftRules((prev) => [...prev, { ...candidate, rule_id: uniqueId }]);
    setSaveSuccessMsg(null);
    setSaveError(null);
  };

  const handleMove = (fromIdx: number, toIdx: number) => {
    if (toIdx < 0 || toIdx >= draftRules.length) {
      return;
    }
    setDraftRules((prev) => {
      const next = [...prev];
      const [item] = next.splice(fromIdx, 1);
      next.splice(toIdx, 0, item);
      return next;
    });
    setSaveSuccessMsg(null);
  };

  const handleSaveDraft = async () => {
    if (isSaving) {
      return;
    }
    setHasValidatedSubmit(true);
    setSaveSuccessMsg(null);
    setSaveError(null);

    if (!validation.isValid) {
      return;
    }

    setIsSaving(true);
    try {
      const sanitizedRules = draftRules.map((r) =>
        sanitizeRuleForPayload(r, ruleSet.currency)
      );
      const updated = await client.updateRuleSetDraft(ruleSet.code, {
        expected_revision: ruleSet.draft_revision,
        draft_rules: sanitizedRules,
        name: draftName.trim(),
      });
      setSaveSuccessMsg(
        `Draft saved cleanly as revision r${updated.draft_revision}.`
      );
      setHasValidatedSubmit(false);
      onSaved(updated);
    } catch (err) {
      const parsed = formatBackendApiErrorDetails(err);
      if (isApiError(err) && err.status === 409) {
        setSaveError({
          isConflict: true,
          title: "Draft Revision Conflict (409)",
          message:
            parsed.summary ||
            "Another update incremented draft_revision. Reload the latest saved draft before saving again.",
          details: parsed.fieldMessages,
        });
      } else {
        setSaveError({
          isConflict: false,
          title: "Failed to save draft",
          message: parsed.summary,
          details: parsed.fieldMessages,
        });
      }
    } finally {
      setIsSaving(false);
    }
  };

  const handleReset = () => {
    setDraftName(ruleSet.name);
    setDraftRules(ruleSet.draft_rules);
    setHasValidatedSubmit(false);
    setSaveError(null);
    setSaveSuccessMsg(null);
  };

  return (
    <Card>
      <CardHeader>
        <div className="space-y-1">
          <div className="flex flex-wrap items-center gap-2">
            <CardTitle>Draft Editor</CardTitle>
            <Badge tone="neutral">Revision r{ruleSet.draft_revision}</Badge>
            {isDirty ? (
              <Badge tone="warning" dot>
                Unsaved changes
              </Badge>
            ) : (
              <Badge tone="success">Saved</Badge>
            )}
          </div>
          <CardDescription>
            Edits are guarded by optimistic locking (expected_revision:{" "}
            {ruleSet.draft_revision}) via PUT /api/v1/rule-sets/{ruleSet.code}
            /draft.
          </CardDescription>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <Button
            size="sm"
            variant="secondary"
            disabled={!isDirty || isSaving}
            onClick={handleReset}
            leftIcon={<RotateCcw aria-hidden="true" className="h-3.5 w-3.5" />}
          >
            Discard Changes
          </Button>
          <Button
            size="sm"
            variant="primary"
            disabled={isSaving}
            onClick={() => void handleSaveDraft()}
            leftIcon={<Save aria-hidden="true" className="h-3.5 w-3.5" />}
          >
            {isSaving ? "Saving Draft…" : "Save Draft"}
          </Button>
        </div>
      </CardHeader>

      <CardContent className="space-y-5">
        {saveSuccessMsg ? (
          <StatusBanner
            tone="success"
            title="Draft Saved"
            message={saveSuccessMsg}
          />
        ) : null}

        {saveError ? (
          <div className="space-y-2">
            <StatusBanner
              tone={saveError.isConflict ? "warning" : "error"}
              title={saveError.title}
              message={saveError.message}
              action={
                saveError.isConflict ? (
                  <Button
                    size="sm"
                    variant="secondary"
                    onClick={() => void onReloadLatest()}
                  >
                    Reload Latest Draft
                  </Button>
                ) : undefined
              }
            />
            {saveError.details.length > 0 ? (
              <ul className="list-disc pl-5 text-xs text-rose-700">
                {saveError.details.map((msg) => (
                  <li key={msg}>{msg}</li>
                ))}
              </ul>
            ) : null}
          </div>
        ) : null}

        {hasValidatedSubmit && !validation.isValid ? (
          <StatusBanner
            tone="error"
            title="Fix validation errors before saving"
            message="One or more workspace or rule fields violate backend schema constraints."
          />
        ) : null}

        <div className="grid grid-cols-1 gap-4 rounded-md border border-slate-200 bg-slate-50/70 p-4 sm:grid-cols-2">
          <FormField
            id="draft-rs-name"
            label="Workspace Display Name"
            required
            error={hasValidatedSubmit ? validation.workspaceNameError : null}
          >
            <TextInput
              id="draft-rs-name"
              value={draftName}
              disabled={isSaving}
              maxLength={200}
              hasError={
                hasValidatedSubmit && Boolean(validation.workspaceNameError)
              }
              onChange={(e) => {
                setDraftName(e.target.value);
                setSaveSuccessMsg(null);
              }}
            />
          </FormField>

          <FormField
            id="draft-add-rule-type"
            label="Add Promotion Rule by Type"
            hint="Select a discriminated rule_type matching the backend PromotionRule schema."
          >
            <div className="flex items-center gap-2">
              <SelectInput
                id="draft-add-rule-type"
                value={newRuleType}
                disabled={isSaving}
                onChange={(e) =>
                  setNewRuleType(e.target.value as PromotionRuleType)
                }
              >
                {(Object.keys(RULE_TYPE_LABELS) as PromotionRuleType[]).map(
                  (typeKey) => (
                    <option key={typeKey} value={typeKey}>
                      {RULE_TYPE_LABELS[typeKey]}
                    </option>
                  )
                )}
              </SelectInput>
              <Button
                variant="secondary"
                size="md"
                disabled={isSaving}
                onClick={handleAddRule}
                leftIcon={<Plus aria-hidden="true" className="h-4 w-4" />}
              >
                Add Rule
              </Button>
            </div>
          </FormField>
        </div>

        {draftRules.length === 0 ? (
          <EmptyState
            title="No rules in draft"
            description="Select a promotion rule type above and click Add Rule to compose rules for this draft."
          />
        ) : (
          <div className="space-y-4">
            {draftRules.map((rule, index) => (
              <PromotionRuleFormCard
                key={`${index}-${rule.rule_type}`}
                rule={rule}
                index={index}
                totalRules={draftRules.length}
                currency={ruleSet.currency}
                errors={
                  hasValidatedSubmit ? validation.ruleErrors[index] : undefined
                }
                disabled={isSaving}
                onChange={(updatedRule) => {
                  setDraftRules((prev) =>
                    prev.map((item, idx) => (idx === index ? updatedRule : item))
                  );
                  setSaveSuccessMsg(null);
                }}
                onRemove={() => {
                  setDraftRules((prev) => prev.filter((_, idx) => idx !== index));
                  setSaveSuccessMsg(null);
                }}
                onMoveUp={() => handleMove(index, index - 1)}
                onMoveDown={() => handleMove(index, index + 1)}
              />
            ))}
          </div>
        )}
      </CardContent>
    </Card>
  );
}
