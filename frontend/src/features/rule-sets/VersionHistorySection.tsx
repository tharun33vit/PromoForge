import { useCallback, useEffect, useRef, useState } from "react";
import { ChevronLeft, ChevronRight, Eye, History, RefreshCw } from "lucide-react";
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
  DataTable,
  TableBody,
  TableHead,
  Td,
  Th,
} from "../../components/ui";
import { ApiClient, isApiError } from "../../lib/api";
import { formatIsoTimestamp } from "../../lib/utils/format";
import type {
  RuleSetVersionDetailResponse,
  RuleSetVersionSummaryResponse,
} from "../../types/api";
import { HistoricalVersionModal } from "./HistoricalVersionModal";

export interface VersionHistorySectionProps {
  client: ApiClient;
  ruleSetCode: string;
  activeVersionId: string | null;
  refreshTrigger: number;
  onRequestActivateVersion?: (version: RuleSetVersionDetailResponse) => void;
}

export function VersionHistorySection({
  client,
  ruleSetCode,
  activeVersionId,
  refreshTrigger,
  onRequestActivateVersion,
}: VersionHistorySectionProps) {
  const limit = 10;
  const [offset, setOffset] = useState<number>(0);
  const [total, setTotal] = useState<number>(0);
  const [versions, setVersions] = useState<RuleSetVersionSummaryResponse[]>([]);
  const [isLoading, setIsLoading] = useState<boolean>(true);
  const [error, setError] = useState<string | null>(null);

  const [inspectVersionNum, setInspectVersionNum] = useState<number | null>(null);
  const [inspectDetail, setInspectDetail] =
    useState<RuleSetVersionDetailResponse | null>(null);
  const [isInspectLoading, setIsInspectLoading] = useState<boolean>(false);
  const [inspectError, setInspectError] = useState<string | null>(null);

  const mountedRef = useRef(true);
  const listAbortRef = useRef<AbortController | null>(null);

  const loadVersions = useCallback(
    async (pageOffset: number) => {
      listAbortRef.current?.abort();
      const controller = new AbortController();
      listAbortRef.current = controller;

      if (mountedRef.current) {
        setIsLoading(true);
        setError(null);
      }

      try {
        const res = await client.listRuleSetVersions(
          ruleSetCode,
          { limit, offset: pageOffset },
          { signal: controller.signal }
        );
        if (!mountedRef.current || controller.signal.aborted) {
          return;
        }
        setVersions(res.versions);
        setTotal(res.total);
        setError(null);
      } catch (err) {
        if (!mountedRef.current || controller.signal.aborted) {
          return;
        }
        setVersions([]);
        setError(
          isApiError(err)
            ? err.message
            : "Failed to load version history."
        );
      } finally {
        if (mountedRef.current && !controller.signal.aborted) {
          setIsLoading(false);
        }
      }
    },
    [client, ruleSetCode]
  );

  useEffect(() => {
    mountedRef.current = true;
    void loadVersions(offset);
    return () => {
      mountedRef.current = false;
      listAbortRef.current?.abort();
    };
  }, [offset, refreshTrigger, loadVersions]);

  const loadVersionDetail = async (versionNumber: number) => {
    setInspectVersionNum(versionNumber);
    setInspectDetail(null);
    setInspectError(null);
    setIsInspectLoading(true);

    try {
      const detail = await client.getRuleSetVersion(ruleSetCode, versionNumber);
      if (mountedRef.current) {
        setInspectDetail(detail);
      }
    } catch (err) {
      if (mountedRef.current) {
        setInspectError(
          isApiError(err)
            ? err.message
            : `Failed to fetch version v${versionNumber}.`
        );
      }
    } finally {
      if (mountedRef.current) {
        setIsInspectLoading(false);
      }
    }
  };

  return (
    <Card>
      <CardHeader>
        <div>
          <CardTitle>Published Version History</CardTitle>
          <CardDescription>
            Immutable snapshots verified by canonical SHA-256 digest via GET
            /api/v1/rule-sets/{ruleSetCode}/versions.
          </CardDescription>
        </div>

        <Button
          size="sm"
          variant="secondary"
          disabled={isLoading}
          onClick={() => void loadVersions(offset)}
          leftIcon={<RefreshCw aria-hidden="true" className="h-3.5 w-3.5" />}
        >
          Refresh History
        </Button>
      </CardHeader>

      <CardContent className="p-0">
        {isLoading ? (
          <LoadingState label="Loading version history…" />
        ) : error ? (
          <div className="p-5">
            <StatusBanner
              tone="error"
              title="Could not load version history"
              message={error}
              action={
                <Button
                  size="sm"
                  variant="secondary"
                  onClick={() => void loadVersions(offset)}
                >
                  Retry
                </Button>
              }
            />
          </div>
        ) : versions.length === 0 ? (
          <EmptyState
            icon={<History aria-hidden="true" className="h-5 w-5" />}
            title="No published versions yet"
            description="Save your draft rules and click Publish Draft to create the first immutable snapshot (v1)."
          />
        ) : (
          <DataTable>
            <TableHead>
              <tr>
                <Th>Version</Th>
                <Th>Status</Th>
                <Th>SHA-256 Digest</Th>
                <Th>Created By</Th>
                <Th>Created At</Th>
                <Th className="text-right">Snapshot</Th>
              </tr>
            </TableHead>
            <TableBody>
              {versions.map((ver) => {
                const isActive = ver.id === activeVersionId;
                return (
                  <tr key={ver.id} className="hover:bg-slate-50/80">
                    <Td className="font-mono text-xs font-semibold text-slate-900">
                      v{ver.version_number}
                    </Td>
                    <Td>
                      {isActive ? (
                        <Badge tone="success" dot>
                          Active
                        </Badge>
                      ) : (
                        <Badge tone="neutral">Immutable</Badge>
                      )}
                    </Td>
                    <Td
                      title={ver.content_sha256}
                      className="font-mono text-xs text-slate-600"
                    >
                      {ver.content_sha256.slice(0, 14)}…
                    </Td>
                    <Td className="text-xs text-slate-700">{ver.created_by}</Td>
                    <Td className="whitespace-nowrap text-xs text-slate-500">
                      {formatIsoTimestamp(ver.created_at)}
                    </Td>
                    <Td className="text-right">
                      <Button
                        size="sm"
                        variant="secondary"
                        onClick={() => void loadVersionDetail(ver.version_number)}
                        leftIcon={<Eye aria-hidden="true" className="h-3.5 w-3.5" />}
                      >
                        Inspect v{ver.version_number}
                      </Button>
                    </Td>
                  </tr>
                );
              })}
            </TableBody>
          </DataTable>
        )}
      </CardContent>

      {!isLoading && !error && total > limit ? (
        <div className="flex items-center justify-between border-t border-slate-200 px-5 py-3 text-xs text-slate-600">
          <span className="tabular-nums">
            Showing {offset + 1}–{Math.min(offset + versions.length, total)} of{" "}
            {total} versions
          </span>
          <div className="flex items-center gap-2">
            <Button
              size="sm"
              variant="secondary"
              disabled={offset === 0}
              onClick={() => setOffset(Math.max(0, offset - limit))}
              leftIcon={<ChevronLeft aria-hidden="true" className="h-3.5 w-3.5" />}
            >
              Newer
            </Button>
            <Button
              size="sm"
              variant="secondary"
              disabled={offset + limit >= total}
              onClick={() => setOffset(offset + limit)}
            >
              <span>Older</span>
              <ChevronRight aria-hidden="true" className="h-3.5 w-3.5" />
            </Button>
          </div>
        </div>
      ) : null}

      <HistoricalVersionModal
        isOpen={inspectVersionNum !== null}
        versionNumber={inspectVersionNum}
        detail={inspectDetail}
        isLoading={isInspectLoading}
        error={inspectError}
        onClose={() => {
          setInspectVersionNum(null);
          setInspectDetail(null);
          setInspectError(null);
        }}
        onRetry={() => {
          if (inspectVersionNum !== null) {
            void loadVersionDetail(inspectVersionNum);
          }
        }}
        onRequestActivate={
          onRequestActivateVersion
            ? (ver) => {
                setInspectVersionNum(null);
                onRequestActivateVersion(ver);
              }
            : undefined
        }
      />
    </Card>
  );
}
