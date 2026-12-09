import { useEffect, useState, type FormEvent } from "react";
import { X } from "lucide-react";
import { StatusBanner } from "../../components/feedback/StatusBanner";
import { Button, FormField, TextInput } from "../../components/ui";
import { ApiClient, isApiError } from "../../lib/api";
import type { RuleSetDetailResponse } from "../../types/api";
import {
  formatBackendApiErrorDetails,
  validateCreateRuleSetForm,
  type CreateRuleSetFieldErrors,
} from "./ruleValidation";

export interface CreateRuleSetModalProps {
  isOpen: boolean;
  client: ApiClient;
  onClose: () => void;
  onCreated: (created: RuleSetDetailResponse) => void;
}

export function CreateRuleSetModal({
  isOpen,
  client,
  onClose,
  onCreated,
}: CreateRuleSetModalProps) {
  const [code, setCode] = useState("");
  const [name, setName] = useState("");
  const [currency, setCurrency] = useState("USD");
  const [fieldErrors, setFieldErrors] = useState<CreateRuleSetFieldErrors>({});
  const [submitError, setSubmitError] = useState<{
    title: string;
    message: string;
    details: string[];
  } | null>(null);
  const [isSubmitting, setIsSubmitting] = useState(false);

  useEffect(() => {
    if (!isOpen) {
      return;
    }
    setCode("");
    setName("");
    setCurrency("USD");
    setFieldErrors({});
    setSubmitError(null);
    setIsSubmitting(false);
  }, [isOpen]);

  useEffect(() => {
    if (!isOpen) {
      return;
    }
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape" && !isSubmitting) {
        onClose();
      }
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [isOpen, isSubmitting, onClose]);

  if (!isOpen) {
    return null;
  }

  const handleSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (isSubmitting) {
      return;
    }

    const errors = validateCreateRuleSetForm({ code, name, currency });
    setFieldErrors(errors);
    setSubmitError(null);
    if (Object.keys(errors).length > 0) {
      return;
    }

    setIsSubmitting(true);
    try {
      const created = await client.createRuleSet({
        code: code.trim(),
        name: name.trim(),
        currency: currency.trim().toUpperCase(),
        draft_rules: [],
      });
      onCreated(created);
    } catch (err) {
      const parsed = formatBackendApiErrorDetails(err);
      if (isApiError(err) && err.status === 409) {
        setSubmitError({
          title: "Rule-set code already exists (409 Conflict)",
          message: parsed.summary,
          details: parsed.fieldMessages,
        });
      } else {
        setSubmitError({
          title: "Failed to create rule set",
          message: parsed.summary,
          details: parsed.fieldMessages,
        });
      }
    } finally {
      setIsSubmitting(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center p-4">
      <div
        aria-hidden="true"
        onClick={() => {
          if (!isSubmitting) {
            onClose();
          }
        }}
        className="fixed inset-0 bg-slate-900/50 backdrop-blur-[1px]"
      />

      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="create-ruleset-title"
        className="relative z-10 w-full max-w-lg rounded-lg border border-slate-200 bg-white p-6 shadow-lg"
      >
        <div className="flex items-start justify-between gap-3 border-b border-slate-200 pb-4">
          <div>
            <h2
              id="create-ruleset-title"
              className="text-base font-semibold text-slate-900"
            >
              Create Rule Set
            </h2>
            <p className="mt-0.5 text-xs text-slate-500">
              Creates a currency-scoped rule-set workspace with an empty initial
              draft (revision r1).
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            disabled={isSubmitting}
            aria-label="Close create dialog"
            className="rounded-md p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-700 disabled:opacity-50"
          >
            <X aria-hidden="true" className="h-4 w-4" />
          </button>
        </div>

        <form onSubmit={(e) => void handleSubmit(e)} noValidate className="mt-4 space-y-4">
          {submitError ? (
            <div className="space-y-1.5">
              <StatusBanner
                tone="error"
                title={submitError.title}
                message={submitError.message}
              />
              {submitError.details.length > 0 ? (
                <ul className="list-disc pl-5 text-xs text-rose-700">
                  {submitError.details.map((msg) => (
                    <li key={msg}>{msg}</li>
                  ))}
                </ul>
              ) : null}
            </div>
          ) : null}

          <FormField
            id="create-rs-code"
            label="Rule-Set Code"
            required
            hint="Unique logical identifier (1–64 characters, e.g. holiday-2026)."
            error={fieldErrors.code}
          >
            <TextInput
              id="create-rs-code"
              name="code"
              value={code}
              onChange={(e) => {
                setCode(e.target.value);
                if (fieldErrors.code) {
                  setFieldErrors((prev) => ({ ...prev, code: undefined }));
                }
              }}
              placeholder="e.g. spring-promo-2027"
              maxLength={64}
              hasError={Boolean(fieldErrors.code)}
              disabled={isSubmitting}
            />
          </FormField>

          <FormField
            id="create-rs-name"
            label="Display Name"
            required
            hint="Human-readable workspace title (1–200 characters)."
            error={fieldErrors.name}
          >
            <TextInput
              id="create-rs-name"
              name="name"
              value={name}
              onChange={(e) => {
                setName(e.target.value);
                if (fieldErrors.name) {
                  setFieldErrors((prev) => ({ ...prev, name: undefined }));
                }
              }}
              placeholder="e.g. Spring Storewide Promotions"
              maxLength={200}
              hasError={Boolean(fieldErrors.name)}
              disabled={isSubmitting}
            />
          </FormField>

          <FormField
            id="create-rs-currency"
            label="Currency"
            required
            hint="3-letter ASCII ISO currency code enforced on all rules in this workspace."
            error={fieldErrors.currency}
          >
            <TextInput
              id="create-rs-currency"
              name="currency"
              value={currency}
              onChange={(e) => {
                setCurrency(e.target.value.toUpperCase());
                if (fieldErrors.currency) {
                  setFieldErrors((prev) => ({ ...prev, currency: undefined }));
                }
              }}
              placeholder="USD"
              maxLength={3}
              className="font-mono uppercase"
              hasError={Boolean(fieldErrors.currency)}
              disabled={isSubmitting}
            />
          </FormField>

          <div className="flex items-center justify-end gap-2.5 border-t border-slate-200 pt-4">
            <Button
              variant="secondary"
              size="md"
              onClick={onClose}
              disabled={isSubmitting}
            >
              Cancel
            </Button>
            <Button type="submit" variant="primary" size="md" disabled={isSubmitting}>
              {isSubmitting ? "Creating…" : "Create Rule Set"}
            </Button>
          </div>
        </form>
      </div>
    </div>
  );
}
