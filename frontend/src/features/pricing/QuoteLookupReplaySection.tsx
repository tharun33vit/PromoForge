import { useEffect, useState, type FormEvent } from "react";
import { FileSearch, RotateCcw } from "lucide-react";
import { StatusBanner } from "../../components/feedback/StatusBanner";
import {
  Button,
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
  FormField,
  TextInput,
} from "../../components/ui";

import { isValidUuid } from "../../lib/utils/format";
export interface QuoteLookupReplaySectionProps {
  activeQuoteId: string | null;
  isBusy: boolean;
  lookupError: { title: string; message: string; details: string[] } | null;
  onRetrieveQuote: (quoteId: string) => void;
  onReplayQuote: (quoteId: string) => void;
}

export function QuoteLookupReplaySection({
  activeQuoteId,
  isBusy,
  lookupError,
  onRetrieveQuote,
  onReplayQuote,
}: QuoteLookupReplaySectionProps) {
  const [quoteIdInput, setQuoteIdInput] = useState<string>(activeQuoteId ?? "");
  const [validationError, setValidationError] = useState<string | null>(null);

  useEffect(() => {
    if (activeQuoteId) {
      setQuoteIdInput(activeQuoteId);
      setValidationError(null);
    }
  }, [activeQuoteId]);

  const validateQuoteId = (): string | null => {
    const trimmed = quoteIdInput.trim();
    if (!trimmed) {
      setValidationError("Enter a quote_id UUID to retrieve or replay.");
      return null;
    }
    if (!isValidUuid(trimmed)) {
      setValidationError("quote_id must be a valid UUID string.");
      return null;
    }
    setValidationError(null);
    return trimmed;
  };

  const handleRetrieveSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (isBusy) {
      return;
    }
    const validId = validateQuoteId();
    if (validId) {
      onRetrieveQuote(validId);
    }
  };

  const handleReplayClick = () => {
    if (isBusy) {
      return;
    }
    const validId = validateQuoteId();
    if (validId) {
      onReplayQuote(validId);
    }
  };

  return (
    <Card>
      <CardHeader>
        <div>
          <CardTitle>Quote Lookup &amp; Historical Replay</CardTitle>
          <CardDescription>
            Retrieve any persisted quote by quote_id (GET
            /api/v1/pricing/quotes/&#123;quote_id&#125;) or verify deterministic
            historical replay against its original immutable rule-set snapshot.
          </CardDescription>
        </div>
      </CardHeader>
      <CardContent className="space-y-4">
        {lookupError ? (
          <div className="space-y-1.5">
            <StatusBanner
              tone="error"
              title={lookupError.title}
              message={lookupError.message}
            />
            {lookupError.details.length > 0 ? (
              <ul className="list-disc pl-5 text-xs text-rose-700">
                {lookupError.details.map((detail) => (
                  <li key={detail}>{detail}</li>
                ))}
              </ul>
            ) : null}
          </div>
        ) : null}

        <form
          onSubmit={handleRetrieveSubmit}
          noValidate
          className="flex flex-col gap-3 sm:flex-row sm:items-end"
        >
          <div className="flex-1">
            <FormField
              id="lookup-quote-id"
              label="Quote ID (UUID)"
              error={validationError}
            >
              <TextInput
                id="lookup-quote-id"
                value={quoteIdInput}
                disabled={isBusy}
                placeholder="e.g. 11111111-1111-4111-8111-111111111111"
                hasError={Boolean(validationError)}
                className="font-mono text-xs"
                onChange={(e) => {
                  setQuoteIdInput(e.target.value);
                  if (validationError) {
                    setValidationError(null);
                  }
                }}
              />
            </FormField>
          </div>

          <div className="flex shrink-0 items-center gap-2">
            <Button
              type="submit"
              variant="secondary"
              size="md"
              disabled={isBusy}
              leftIcon={<FileSearch aria-hidden="true" className="h-4 w-4" />}
            >
              Retrieve Quote
            </Button>
            <Button
              type="button"
              variant="secondary"
              size="md"
              disabled={isBusy}
              onClick={handleReplayClick}
              leftIcon={<RotateCcw aria-hidden="true" className="h-4 w-4" />}
            >
              Replay Quote
            </Button>
          </div>
        </form>
      </CardContent>
    </Card>
  );
}
