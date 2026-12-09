import { useCallback, useEffect, useRef, useState } from "react";
import { ArrowLeft, RefreshCw, Rocket } from "lucide-react";
import { LoadingState } from "../../components/feedback/StateViews";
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
import { ApiClient, isApiError } from "../../lib/api";
import { formatIsoTimestamp } from "../../lib/utils/format";
import type {
  RuleSetDetailResponse,
  RuleSetPublishResponse,
  RuleSetVersionDetailResponse,
} from "../../types/api";
import { DraftRulesEditor } from "./DraftRulesEditor";
import { formatBackendApiErrorDetails } from "./ruleValidation";
import { VersionHistorySection } from "./VersionHistorySection";

export interface RuleSetDetailPageProps {
  client: ApiClient;
  ruleSetCode: string;
  onBackToList: () => void;
}

type PendingPublishTarget =
  | { kind: "draft" }
  | { kind: "historical"; version: RuleSetVersionDetailResponse };

export function RuleSetDetailPage({
  client,
  ruleSetCode,
  onBackToList,
}: RuleSetDetailPageProps) {
  const [ruleSet, setRuleSet] = useState<RuleSetDetailResponse | null>(null);
  const [isLoading, setIsLoading] = useState<boolean>(true);
  const [loadError, setLoadError] = useState<string | null>(null);

  const [isDraftDirty, setIsDraftDirty] = useState<boolean>(false);
  const [publishedBy, setPublishedBy] = useState<string>("system");
  const [pendingPublish, setPendingPublish] =
    useState<PendingPublishTarget | null>(null);
  const [isPublishing, setIsPublishing] = useState<boolean>(false);
  const [publishResult, setPublishResult] =
    useState<RuleSetPublishResponse | null>(null);
  const [publishError, setPublishError] = useState<{
    title: string;
    message: string;
  } | null>(null);
  const [historyRefreshTrigger, setHistoryRefreshTrigger] = useState<number>(0);

  const mountedRef = useRef(true);
  const abortRef = useRef<AbortController | null>(null);

  const loadRuleSet = useCallback(async () => {
    abortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;

    if (mountedRef.current) {
      setIsLoading(true);
      setLoadError(null);
    }

    try {
      const detail = await client.getRuleSet(ruleSetCode, {
        signal: controller.signal,
      });
      if (!mountedRef.current || controller.signal.aborted) {
        return;
      }
      setRuleSet(detail);
      setLoadError(null);
    } catch (err) {
      if (!mountedRef.current || controller.signal.aborted) {
        return;
      }
      setRuleSet(null);
      setLoadError(
        isApiError(err)
          ? err.message
          : `Failed to load rule set '${ruleSetCode}'.`
      );
    } finally {
      if (mountedRef.current && !controller.signal.aborted) {
        setIsLoading(false);
      }
    }
  }, [client, ruleSetCode]);

  useEffect(() => {
    mountedRef.current = true;
    setIsDraftDirty(false);
    setPublishResult(null);
    setPublishError(null);
    void loadRuleSet();
    return () => {
      mountedRef.current = false;
      abortRef.current?.abort();
    };
  }, [loadRuleSet]);

  const handleConfirmPublish = async () => {
    if (!ruleSet || !pendingPublish || isPublishing) {
      return;
    }

    const actor = publishedBy.trim() || "system";
    setIsPublishing(true);
    setPublishError(null);
    setPublishResult(null);

    try {
      const res =
        pendingPublish.kind === "historical"
          ? await client.publishRuleSet(ruleSet.code, {
              published_by: actor,
              version_id: pendingPublish.version.version_id,
            })
          : await client.publishRuleSet(ruleSet.code, {
              published_by: actor,
            });

      if (mountedRef.current) {
        setPublishResult(res);
        setPendingPublish(null);
        setHistoryRefreshTrigger((n) => n + 1);
      }
      await loadRuleSet();
    } catch (err) {
      if (mountedRef.current) {
        const parsed = formatBackendApiErrorDetails(err);
        setPendingPublish(null);
        setPublishError({
          title:
            isApiError(err) && err.status === 409
              ? "Publication Conflict (409)"
              : "Publication Failed",
          message: parsed.summary,
        });
      }
    } finally {
      if (mountedRef.current) {
        setIsPublishing(false);
      }
    }
  };

  if (isLoading) {
    return <LoadingState label={`Loading rule set '${ruleSetCode}'…`} />;
  }

  if (loadError || !ruleSet) {
    return (
      <div className="space-y-4">
        <Button
          size="sm"
          variant="secondary"
          onClick={onBackToList}
          leftIcon={<ArrowLeft aria-hidden="true" className="h-3.5 w-3.5" />}
        >
          Back to Rule Sets
        </Button>
        <StatusBanner
          tone="error"
          title="Unable to open rule set"
          message={loadError ?? `Rule set '${ruleSetCode}' not found.`}
          action={
            <Button
              size="sm"
              variant="secondary"
              onClick={() => void loadRuleSet()}
            >
              Retry
            </Button>
          }
        />
      </div>
    );
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-3">
          <Button
            size="sm"
            variant="secondary"
            onClick={onBackToList}
            leftIcon={<ArrowLeft aria-hidden="true" className="h-3.5 w-3.5" />}
          >
            Back to Rule Sets
          </Button>
          <div>
            <div className="flex flex-wrap items-center gap-2">
              <h2 className="text-lg font-semibold text-slate-900">
                {ruleSet.name}
              </h2>
              <Badge tone="neutral" className="font-mono">
                {ruleSet.code}
              </Badge>
              <Badge tone="info" className="font-mono">
                {ruleSet.currency}
              </Badge>
            </div>
          </div>
        </div>

        <Button
          size="sm"
          variant="secondary"
          onClick={() => {
            void loadRuleSet();
            setHistoryRefreshTrigger((n) => n + 1);
          }}
          leftIcon={<RefreshCw aria-hidden="true" className="h-3.5 w-3.5" />}
        >
          Reload All
        </Button>
      </div>

      {publishResult ? (
        <StatusBanner
          tone="success"
          title={`Published v${publishResult.version_number} as Active Snapshot`}
          message={`Version ${publishResult.version_number} (${publishResult.content_sha256.slice(0, 12)}…) published by ${publishResult.published_by}.`}
        />
      ) : null}

      {publishError ? (
        <StatusBanner
          tone="error"
          title={publishError.title}
          message={publishError.message}
          action={
            <Button
              size="sm"
              variant="secondary"
              onClick={() => void loadRuleSet()}
            >
              Refresh State
            </Button>
          }
        />
      ) : null}

      {/* Metadata & Publish card */}
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-3">
        <Card className="lg:col-span-2">
          <CardHeader>
            <div>
              <CardTitle>Rule-Set Metadata &amp; Active Pointer</CardTitle>
              <CardDescription>
                Workspace identity, draft revision cursor, and currently published
                snapshot.
              </CardDescription>
            </div>
            {ruleSet.active_version ? (
              <Badge tone="success" dot>
                Active v{ruleSet.active_version.active_version_number}
              </Badge>
            ) : (
              <Badge tone="neutral">Draft Only (Unpublished)</Badge>
            )}
          </CardHeader>
          <CardContent>
            <dl className="grid grid-cols-1 gap-4 text-sm sm:grid-cols-3">
              <div>
                <dt className="text-xs font-medium text-slate-500">
                  Draft Revision
                </dt>
                <dd className="mt-1 tabular-nums font-semibold text-slate-900">
                  r{ruleSet.draft_revision} ({ruleSet.draft_rules.length}{" "}
                  {ruleSet.draft_rules.length === 1 ? "saved rule" : "saved rules"})
                </dd>
              </div>
              <div>
                <dt className="text-xs font-medium text-slate-500">
                  Next Publish Version
                </dt>
                <dd className="mt-1 tabular-nums font-semibold text-slate-900">
                  v{ruleSet.next_version_number}
                </dd>
              </div>
              <div>
                <dt className="text-xs font-medium text-slate-500">
                  Updated At
                </dt>
                <dd className="mt-1 text-xs text-slate-700">
                  {formatIsoTimestamp(ruleSet.updated_at)}
                </dd>
              </div>
              {ruleSet.active_version ? (
                <>
                  <div>
                    <dt className="text-xs font-medium text-slate-500">
                      Active Version ID
                    </dt>
                    <dd className="mt-1 truncate font-mono text-xs text-slate-700">
                      {ruleSet.active_version.active_version_id}
                    </dd>
                  </div>
                  <div>
                    <dt className="text-xs font-medium text-slate-500">
                      Published By
                    </dt>
                    <dd className="mt-1 text-xs font-medium text-slate-800">
                      {ruleSet.active_version.published_by}
                    </dd>
                  </div>
                  <div>
                    <dt className="text-xs font-medium text-slate-500">
                      Published At
                    </dt>
                    <dd className="mt-1 text-xs text-slate-700">
                      {formatIsoTimestamp(ruleSet.active_version.published_at)}
                    </dd>
                  </div>
                </>
              ) : null}
            </dl>
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <div>
              <CardTitle>Publish Workflow</CardTitle>
              <CardDescription>
                Create an immutable snapshot from saved draft rules.
              </CardDescription>
            </div>
          </CardHeader>
          <CardContent className="space-y-4">
            <FormField
              id="publish-actor"
              label="Published By"
              hint="Attribution stored with this version activation."
            >
              <TextInput
                id="publish-actor"
                value={publishedBy}
                maxLength={128}
                disabled={isPublishing}
                onChange={(e) => setPublishedBy(e.target.value)}
              />
            </FormField>

            {isDraftDirty ? (
              <p className="rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-800">
                Save your unsaved draft edits before publishing so v
                {ruleSet.next_version_number} includes your latest changes.
              </p>
            ) : null}

            <Button
              variant="primary"
              size="md"
              className="w-full"
              disabled={isDraftDirty || isPublishing}
              onClick={() => setPendingPublish({ kind: "draft" })}
              leftIcon={<Rocket aria-hidden="true" className="h-4 w-4" />}
            >
              {isPublishing
                ? "Publishing…"
                : `Publish Draft as v${ruleSet.next_version_number}`}
            </Button>
          </CardContent>
        </Card>
      </div>

      {/* Draft editor */}
      <DraftRulesEditor
        client={client}
        ruleSet={ruleSet}
        onDirtyChange={setIsDraftDirty}
        onSaved={(updated) => setRuleSet(updated)}
        onReloadLatest={loadRuleSet}
      />

      {/* Version history & read-only snapshot inspector */}
      <VersionHistorySection
        client={client}
        ruleSetCode={ruleSet.code}
        activeVersionId={ruleSet.active_version?.active_version_id ?? null}
        refreshTrigger={historyRefreshTrigger}
        onRequestActivateVersion={(version) =>
          setPendingPublish({ kind: "historical", version })
        }
      />

      <ConfirmDialog
        isOpen={pendingPublish !== null}
        title={
          pendingPublish?.kind === "historical"
            ? `Activate Historical Version v${pendingPublish.version.version_number}?`
            : `Publish Draft as Immutable Version v${ruleSet.next_version_number}?`
        }
        description={
          pendingPublish?.kind === "historical" ? (
            <span>
              Activating historical snapshot{" "}
              <strong>v{pendingPublish.version.version_number}</strong> updates
              the live active pointer for{" "}
              <code className="font-mono">{ruleSet.code}</code> and refreshes
              the backend snapshot cache. The snapshot itself remains immutable.
            </span>
          ) : (
            <span>
              Publishing commits the saved draft (revision r
              {ruleSet.draft_revision}, {ruleSet.draft_rules.length}{" "}
              {ruleSet.draft_rules.length === 1 ? "rule" : "rules"}) into a new{" "}
              <strong>
                immutable SHA-256 verified snapshot v
                {ruleSet.next_version_number}
              </strong>{" "}
              and promotes it to the active version for pricing. Published
              versions cannot be edited.
            </span>
          )
        }
        confirmLabel={
          pendingPublish?.kind === "historical"
            ? `Activate v${pendingPublish.version.version_number}`
            : `Confirm Publish v${ruleSet.next_version_number}`
        }
        isSubmitting={isPublishing}
        onConfirm={() => void handleConfirmPublish()}
        onCancel={() => {
          if (!isPublishing) {
            setPendingPublish(null);
          }
        }}
      />
    </div>
  );
}
