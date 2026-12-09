import { useEffect, useState, type FormEvent } from "react";
import { CheckCircle2, FileSearch, Lock, RefreshCw, XCircle } from "lucide-react";
import { EmptyState, LoadingState } from "../../components/feedback/StateViews";
import { StatusBanner } from "../../components/feedback/StatusBanner";
import {
  Badge,
  Button,
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
  ConfirmDialog,
  FormField,
  TextInput,
} from "../../components/ui";
import { ApiClient } from "../../lib/api";
import { formatIsoTimestamp } from "../../lib/utils/format";
import type { RedemptionResponse } from "../../types/api";
import {
  extractRedemptionApiError,
  isValidUuid,
  REDEMPTION_STATUS_META,
} from "./redemptionHelpers";

export interface RedemptionLookupAndDetailsPanelProps {
  client: ApiClient;
  selectedRedemption: RedemptionResponse | null;
  onRedemptionUpdated: (redemption: RedemptionResponse | null) => void;
}

type PendingTransition = "confirm" | "release" | null;

export function RedemptionLookupAndDetailsPanel({
  client,
  selectedRedemption,
  onRedemptionUpdated,
}: RedemptionLookupAndDetailsPanelProps) {
  const [lookupInput, setLookupInput] = useState<string>(
    selectedRedemption?.redemption_id ?? ""
  );
  const [lookupValidationError, setLookupValidationError] = useState<
    string | null
  >(null);
  const [isFetching, setIsFetching] = useState<boolean>(false);
  const [fetchError, setFetchError] = useState<{
    title: string;
    message: string;
  } | null>(null);

  const [confirmOrderId, setConfirmOrderId] = useState<string>("");
  const [orderIdValidationError, setOrderIdValidationError] = useState<
    string | null
  >(null);
  const [pendingAction, setPendingAction] = useState<PendingTransition>(null);
  const [isMutating, setIsMutating] = useState<boolean>(false);
  const [actionSuccessMsg, setActionSuccessMsg] = useState<string | null>(null);
  const [actionError, setActionError] = useState<{
    title: string;
    message: string;
  } | null>(null);

  useEffect(() => {
    if (selectedRedemption) {
      setLookupInput(selectedRedemption.redemption_id);
      setLookupValidationError(null);
      setFetchError(null);
    }
  }, [selectedRedemption]);

  const fetchById = async (redemptionId: string) => {
    setIsFetching(true);
    setFetchError(null);
    setActionError(null);
    setActionSuccessMsg(null);

    try {
      const row = await client.getRedemption(redemptionId);
      onRedemptionUpdated(row);
    } catch (err) {
      onRedemptionUpdated(null);
      const parsed = extractRedemptionApiError(err);
      setFetchError({ title: parsed.title, message: parsed.message });
    } finally {
      setIsFetching(false);
    }
  };

  const handleLookupSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (isFetching || isMutating) {
      return;
    }
    const trimmed = lookupInput.trim();
    if (!trimmed) {
      setLookupValidationError("Enter a redemption_id UUID to look up.");
      return;
    }
    if (!isValidUuid(trimmed)) {
      setLookupValidationError("redemption_id must be a valid UUID string.");
      return;
    }
    setLookupValidationError(null);
    void fetchById(trimmed);
  };

  const openConfirmDialog = () => {
    const trimmedOrder = confirmOrderId.trim();
    if (trimmedOrder.length > 128) {
      setOrderIdValidationError("order_id must be at most 128 characters.");
      return;
    }
    setOrderIdValidationError(null);
    setActionError(null);
    setActionSuccessMsg(null);
    setPendingAction("confirm");
  };

  const openReleaseDialog = () => {
    setActionError(null);
    setActionSuccessMsg(null);
    setPendingAction("release");
  };

  const executeTransition = async () => {
    if (!selectedRedemption || !pendingAction || isMutating) {
      return;
    }
    const id = selectedRedemption.redemption_id;
    const action = pendingAction;
    setIsMutating(true);
    setActionError(null);
    setActionSuccessMsg(null);

    try {
      const updated =
        action === "confirm"
          ? await client.confirmRedemption(id, {
              order_id:
                confirmOrderId.trim().length > 0
                  ? confirmOrderId.trim()
                  : null,
            })
          : await client.releaseRedemption(id);

      onRedemptionUpdated(updated);
      setPendingAction(null);
      setConfirmOrderId("");
      setActionSuccessMsg(
        action === "confirm"
          ? `Reservation confirmed (status: ${updated.status}).`
          : `Reservation released (status: ${updated.status}).`
      );
    } catch (err) {
      const parsed = extractRedemptionApiError(err);
      setPendingAction(null);
      setActionError({ title: parsed.title, message: parsed.message });
      // On 409 conflicts / expiry, silently refresh authoritative DB state so operator sees current status
      if (parsed.status === 409) {
        try {
          const latest = await client.getRedemption(id);
          onRedemptionUpdated(latest);
        } catch {
          // Preserve conflict banner if refresh also fails
        }
      }
    } finally {
      setIsMutating(false);
    }
  };

  const statusMeta = selectedRedemption
    ? REDEMPTION_STATUS_META[selectedRedemption.status]
    : null;
  const isReserved = selectedRedemption?.status === "RESERVED";

  return (
    <Card>
      <CardHeader>
        <div className="flex items-start gap-2.5">
          <FileSearch
            aria-hidden="true"
            className="mt-0.5 h-4 w-4 shrink-0 text-blue-700"
          />
          <div>
            <CardTitle>Redemption Lookup &amp; State Management</CardTitle>
            <CardDescription>
              Retrieve persisted redemption state via GET
              /api/v1/redemptions/&#123;redemption_id&#125; and confirm or
              release active holds.
            </CardDescription>
          </div>
        </div>

        {selectedRedemption ? (
          <Button
            size="sm"
            variant="secondary"
            disabled={isFetching || isMutating}
            onClick={() => void fetchById(selectedRedemption.redemption_id)}
            leftIcon={<RefreshCw aria-hidden="true" className="h-3.5 w-3.5" />}
          >
            Refresh Details
          </Button>
        ) : null}
      </CardHeader>

      <CardContent className="space-y-6">
        <form
          onSubmit={handleLookupSubmit}
          noValidate
          className="flex flex-col gap-3 sm:flex-row sm:items-end"
        >
          <div className="flex-1">
            <FormField
              id="lookup-redemption-id"
              label="Redemption ID (UUID)"
              error={lookupValidationError}
            >
              <TextInput
                id="lookup-redemption-id"
                value={lookupInput}
                disabled={isFetching || isMutating}
                placeholder="e.g. 22222222-2222-4222-8222-222222222222"
                hasError={Boolean(lookupValidationError)}
                className="font-mono text-xs"
                onChange={(e) => {
                  setLookupInput(e.target.value);
                  if (lookupValidationError) {
                    setLookupValidationError(null);
                  }
                }}
              />
            </FormField>
          </div>

          <Button
            type="submit"
            variant="secondary"
            size="md"
            disabled={isFetching || isMutating}
            leftIcon={<FileSearch aria-hidden="true" className="h-4 w-4" />}
          >
            {isFetching ? "Retrieving…" : "Retrieve Redemption"}
          </Button>
        </form>

        {isFetching ? (
          <LoadingState label="Loading redemption record from PostgreSQL…" />
        ) : fetchError ? (
          <StatusBanner
            tone="error"
            title={fetchError.title}
            message={fetchError.message}
          />
        ) : !selectedRedemption || !statusMeta ? (
          <EmptyState
            icon={<FileSearch aria-hidden="true" className="h-5 w-5" />}
            title="No redemption selected"
            description="Reserve a promotion hold above or enter a redemption_id UUID to inspect its authoritative state, timestamps, and allowed lifecycle actions."
          />
        ) : (
          <div
            data-testid="redemption-details-panel"
            className="space-y-5 border-t border-slate-200 pt-5"
          >
            {actionSuccessMsg ? (
              <StatusBanner
                tone="success"
                title="Lifecycle Transition Complete"
                message={actionSuccessMsg}
              />
            ) : null}

            {actionError ? (
              <StatusBanner
                tone="error"
                title={actionError.title}
                message={actionError.message}
              />
            ) : null}

            {/* Authoritative status banner */}
            <div className="flex flex-wrap items-start justify-between gap-3 rounded-md border border-slate-200 bg-slate-50/70 p-4">
              <div className="space-y-1">
                <div className="flex flex-wrap items-center gap-2">
                  <Badge tone={statusMeta.tone} dot>
                    {statusMeta.label}
                  </Badge>
                  <span className="font-mono text-xs font-semibold text-slate-900">
                    {selectedRedemption.redemption_id}
                  </span>
                </div>
                <p className="text-xs leading-5 text-slate-600">
                  {statusMeta.description}
                </p>
              </div>
              {statusMeta.isTerminal ? (
                <Badge tone="neutral">
                  <Lock aria-hidden="true" className="mr-1 inline h-3 w-3" />
                  Terminal State
                </Badge>
              ) : null}
            </div>

            {/* Metadata grid (strictly backend-returned fields) */}
            <dl className="grid grid-cols-1 gap-4 text-xs sm:grid-cols-2 lg:grid-cols-3">
              <div>
                <dt className="font-medium text-slate-500">Customer ID</dt>
                <dd className="mt-1 font-mono text-slate-900">
                  {selectedRedemption.customer_id}
                </dd>
              </div>
              <div>
                <dt className="font-medium text-slate-500">Rule ID</dt>
                <dd className="mt-1 font-mono text-slate-900">
                  {selectedRedemption.rule_id}
                </dd>
              </div>
              <div>
                <dt className="font-medium text-slate-500">Order ID</dt>
                <dd className="mt-1 font-mono text-slate-900">
                  {selectedRedemption.order_id ?? "Unbound (null)"}
                </dd>
              </div>
              <div>
                <dt className="font-medium text-slate-500">Rule-Set ID</dt>
                <dd className="mt-1 break-all font-mono text-slate-800">
                  {selectedRedemption.rule_set_id}
                </dd>
              </div>
              <div>
                <dt className="font-medium text-slate-500">
                  Pinned Rule-Set Version ID
                </dt>
                <dd className="mt-1 break-all font-mono text-slate-800">
                  {selectedRedemption.rule_set_version_id}
                </dd>
              </div>
              <div>
                <dt className="font-medium text-slate-500">Quote ID / Branch</dt>
                <dd className="mt-1 break-all font-mono text-slate-800">
                  {selectedRedemption.quote_id ?? "None"}
                  {selectedRedemption.branch_id
                    ? ` · branch ${selectedRedemption.branch_id}`
                    : ""}
                </dd>
              </div>
              <div>
                <dt className="font-medium text-slate-500">Reserved At</dt>
                <dd className="mt-1 text-slate-800">
                  {formatIsoTimestamp(selectedRedemption.reserved_at)}
                </dd>
              </div>
              <div>
                <dt className="font-medium text-slate-500">
                  Hold Expires At (TTL {selectedRedemption.ttl_seconds}s)
                </dt>
                <dd className="mt-1 text-slate-800">
                  {formatIsoTimestamp(selectedRedemption.expires_at)}
                </dd>
              </div>
              <div>
                <dt className="font-medium text-slate-500">
                  30-Day Active Window ({selectedRedemption.window_days}d)
                </dt>
                <dd className="mt-1 text-slate-800">
                  {formatIsoTimestamp(selectedRedemption.effective_from)} →{" "}
                  {formatIsoTimestamp(selectedRedemption.active_until)}
                </dd>
              </div>
              <div>
                <dt className="font-medium text-slate-500">Confirmed At</dt>
                <dd className="mt-1 text-slate-800">
                  {formatIsoTimestamp(selectedRedemption.confirmed_at)}
                </dd>
              </div>
              <div>
                <dt className="font-medium text-slate-500">Released At</dt>
                <dd className="mt-1 text-slate-800">
                  {formatIsoTimestamp(selectedRedemption.released_at)}
                </dd>
              </div>
            </dl>

            {/* State-aware lifecycle actions */}
            {isReserved ? (
              <div className="space-y-4 rounded-md border border-slate-200 bg-white p-4">
                <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 sm:items-end">
                  <FormField
                    id="confirm-order-id"
                    label="Order ID to bind on Confirm (optional)"
                    hint="Single-binding attribution stored when confirmed."
                    error={orderIdValidationError}
                  >
                    <TextInput
                      id="confirm-order-id"
                      value={confirmOrderId}
                      disabled={isMutating}
                      placeholder="e.g. ORD-2026-1001"
                      maxLength={128}
                      hasError={Boolean(orderIdValidationError)}
                      onChange={(e) => {
                        setConfirmOrderId(e.target.value);
                        if (orderIdValidationError) {
                          setOrderIdValidationError(null);
                        }
                      }}
                      className="font-mono text-xs"
                    />
                  </FormField>

                  <div className="flex flex-wrap items-center justify-end gap-2.5">
                    <Button
                      variant="secondary"
                      size="md"
                      disabled={isMutating}
                      onClick={openReleaseDialog}
                      leftIcon={<XCircle aria-hidden="true" className="h-4 w-4" />}
                    >
                      Release Hold
                    </Button>
                    <Button
                      variant="primary"
                      size="md"
                      disabled={isMutating}
                      onClick={openConfirmDialog}
                      leftIcon={
                        <CheckCircle2 aria-hidden="true" className="h-4 w-4" />
                      }
                    >
                      Confirm Reservation
                    </Button>
                  </div>
                </div>
              </div>
            ) : (
              <p className="rounded-md border border-slate-200 bg-slate-50 px-4 py-3 text-xs text-slate-600">
                No confirm or release actions are available because this
                redemption is in terminal state{" "}
                <strong className="font-mono">{selectedRedemption.status}</strong>.
              </p>
            )}
          </div>
        )}
      </CardContent>

      <ConfirmDialog
        isOpen={pendingAction !== null}
        title={
          pendingAction === "confirm"
            ? "Confirm Promotion Reservation?"
            : "Release Active Reservation Hold?"
        }
        description={
          pendingAction === "confirm" ? (
            <span>
              Confirming transitions{" "}
              <code className="font-mono">
                {selectedRedemption?.redemption_id}
              </code>{" "}
              from <strong>RESERVED</strong> to <strong>CONFIRMED</strong>,
              finalizing the customer&apos;s{" "}
              {selectedRedemption?.window_days ?? 30}-day claim lock
              {confirmOrderId.trim()
                ? ` and binding order_id '${confirmOrderId.trim()}'`
                : ""}
              .
            </span>
          ) : (
            <span>
              Releasing transitions{" "}
              <code className="font-mono">
                {selectedRedemption?.redemption_id}
              </code>{" "}
              from <strong>RESERVED</strong> to <strong>RELEASED</strong>,
              relinquishing this temporary hold so the customer regains
              eligibility.
            </span>
          )
        }
        confirmLabel={
          pendingAction === "confirm" ? "Confirm Redemption" : "Confirm Release"
        }
        isSubmitting={isMutating}
        onConfirm={() => void executeTransition()}
        onCancel={() => {
          if (!isMutating) {
            setPendingAction(null);
          }
        }}
      />
    </Card>
  );
}
