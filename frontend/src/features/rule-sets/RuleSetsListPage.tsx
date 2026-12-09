import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  ChevronLeft,
  ChevronRight,
  Layers,
  Plus,
  RefreshCw,
  Search,
} from "lucide-react";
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
  DataTable,
  SelectInput,
  TableBody,
  TableHead,
  Td,
  TextInput,
  Th,
} from "../../components/ui";
import { ApiClient, isApiError } from "../../lib/api";
import { formatIsoTimestamp } from "../../lib/utils/format";
import type { RuleSetDetailResponse } from "../../types/api";
import { CreateRuleSetModal } from "./CreateRuleSetModal";

export interface RuleSetsListPageProps {
  client: ApiClient;
  onSelectRuleSet: (code: string) => void;
}

function TableLoadingSkeleton() {
  return (
    <div role="status" aria-label="Loading rule sets" className="divide-y divide-slate-100 p-5">
      {[0, 1, 2, 3].map((row) => (
        <div key={row} className="flex items-center justify-between py-3">
          <div className="flex items-center gap-4">
            <div className="h-4 w-28 animate-pulse rounded bg-slate-200" />
            <div className="h-4 w-44 animate-pulse rounded bg-slate-200" />
          </div>
          <div className="h-4 w-24 animate-pulse rounded bg-slate-200" />
        </div>
      ))}
    </div>
  );
}

export function RuleSetsListPage({
  client,
  onSelectRuleSet,
}: RuleSetsListPageProps) {
  const [limit, setLimit] = useState<number>(20);
  const [offset, setOffset] = useState<number>(0);
  const [total, setTotal] = useState<number>(0);
  const [ruleSets, setRuleSets] = useState<RuleSetDetailResponse[]>([]);
  const [isLoading, setIsLoading] = useState<boolean>(true);
  const [error, setError] = useState<string | null>(null);
  const [pageFilter, setPageFilter] = useState<string>("");
  const [isCreateOpen, setIsCreateOpen] = useState<boolean>(false);

  const mountedRef = useRef(true);
  const abortRef = useRef<AbortController | null>(null);

  const loadPage = useCallback(
    async (pageLimit: number, pageOffset: number) => {
      abortRef.current?.abort();
      const controller = new AbortController();
      abortRef.current = controller;

      if (mountedRef.current) {
        setIsLoading(true);
        setError(null);
      }

      try {
        const res = await client.listRuleSets(
          { limit: pageLimit, offset: pageOffset },
          { signal: controller.signal }
        );
        if (!mountedRef.current || controller.signal.aborted) {
          return;
        }
        setRuleSets(res.rule_sets);
        setTotal(res.total);
        setError(null);
      } catch (err) {
        if (!mountedRef.current || controller.signal.aborted) {
          return;
        }
        setRuleSets([]);
        setError(
          isApiError(err)
            ? err.message
            : "Unable to load rule sets from backend."
        );
      } finally {
        if (mountedRef.current && !controller.signal.aborted) {
          setIsLoading(false);
        }
      }
    },
    [client]
  );

  useEffect(() => {
    mountedRef.current = true;
    void loadPage(limit, offset);
    return () => {
      mountedRef.current = false;
      abortRef.current?.abort();
    };
  }, [limit, offset, loadPage]);

  const filteredRuleSets = useMemo(() => {
    const query = pageFilter.trim().toLowerCase();
    if (!query) {
      return ruleSets;
    }
    return ruleSets.filter(
      (rs) =>
        rs.code.toLowerCase().includes(query) ||
        rs.name.toLowerCase().includes(query)
    );
  }, [pageFilter, ruleSets]);

  const showingFrom = total === 0 ? 0 : offset + 1;
  const showingTo = Math.min(offset + ruleSets.length, total);
  const canGoPrev = offset > 0 && !isLoading;
  const canGoNext = offset + limit < total && !isLoading;

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <p className="text-sm text-slate-600">
            Manage logical rule-set workspaces, edit draft promotion rules, inspect
            immutable snapshots, and publish active versions.
          </p>
        </div>

        <div className="flex items-center gap-2.5">
          <Button
            variant="secondary"
            size="md"
            onClick={() => void loadPage(limit, offset)}
            disabled={isLoading}
            leftIcon={<RefreshCw aria-hidden="true" className="h-4 w-4" />}
          >
            Refresh
          </Button>
          <Button
            variant="primary"
            size="md"
            onClick={() => setIsCreateOpen(true)}
            leftIcon={<Plus aria-hidden="true" className="h-4 w-4" />}
          >
            Create Rule Set
          </Button>
        </div>
      </div>

      <Card>
        <CardHeader>
          <div>
            <CardTitle>Rule-Set Catalog</CardTitle>
            <CardDescription>
              {total === 0 && !isLoading && !error
                ? "0 rule sets persisted"
                : `Total workspaces: ${total} · Paginated via GET /api/v1/rule-sets`}
            </CardDescription>
          </div>

          <div className="flex flex-wrap items-center gap-2.5">
            <div className="relative w-64">
              <Search
                aria-hidden="true"
                className="pointer-events-none absolute left-2.5 top-2.5 h-4 w-4 text-slate-400"
              />
              <TextInput
                aria-label="Filter loaded rule sets by code or name"
                value={pageFilter}
                onChange={(e) => setPageFilter(e.target.value)}
                placeholder="Filter current page…"
                className="pl-8 py-1.5 text-xs"
              />
            </div>

            <SelectInput
              aria-label="Page size"
              value={String(limit)}
              onChange={(e) => {
                setLimit(Number(e.target.value));
                setOffset(0);
              }}
              className="w-28 py-1.5 text-xs"
            >
              <option value="10">10 / page</option>
              <option value="20">20 / page</option>
              <option value="50">50 / page</option>
            </SelectInput>
          </div>
        </CardHeader>

        <CardContent className="p-0">
          {isLoading ? (
            <TableLoadingSkeleton />
          ) : error ? (
            <div className="p-5">
              <StatusBanner
                tone="error"
                title="Failed to load rule sets"
                message={error}
                action={
                  <Button
                    size="sm"
                    variant="secondary"
                    onClick={() => void loadPage(limit, offset)}
                  >
                    Retry
                  </Button>
                }
              />
            </div>
          ) : total === 0 ? (
            <EmptyState
              icon={<Layers aria-hidden="true" className="h-5 w-5" />}
              title="No rule sets in catalog"
              description="Create your first currency-scoped rule set to begin authoring promotion rules and publishing immutable pricing snapshots."
              action={
                <Button
                  variant="primary"
                  size="sm"
                  onClick={() => setIsCreateOpen(true)}
                  leftIcon={<Plus aria-hidden="true" className="h-3.5 w-3.5" />}
                >
                  Create Rule Set
                </Button>
              }
            />
          ) : filteredRuleSets.length === 0 ? (
            <EmptyState
              icon={<Search aria-hidden="true" className="h-5 w-5" />}
              title="No matching rule sets on this page"
              description={`No loaded rule sets match "${pageFilter.trim()}". Clear the page filter or change pages.`}
              action={
                <Button
                  variant="secondary"
                  size="sm"
                  onClick={() => setPageFilter("")}
                >
                  Clear filter
                </Button>
              }
            />
          ) : (
            <DataTable>
              <TableHead>
                <tr>
                  <Th>Code</Th>
                  <Th>Name</Th>
                  <Th>Currency</Th>
                  <Th>Draft</Th>
                  <Th>Active Version</Th>
                  <Th>Last Updated / Published</Th>
                  <Th className="text-right">Action</Th>
                </tr>
              </TableHead>
              <TableBody>
                {filteredRuleSets.map((rs) => (
                  <tr
                    key={rs.id}
                    className="hover:bg-slate-50/80 transition-colors"
                  >
                    <Td>
                      <button
                        type="button"
                        onClick={() => onSelectRuleSet(rs.code)}
                        className="font-mono text-xs font-semibold text-blue-700 hover:text-blue-900 hover:underline"
                      >
                        {rs.code}
                      </button>
                    </Td>
                    <Td className="font-medium text-slate-900">{rs.name}</Td>
                    <Td className="font-mono text-xs">{rs.currency}</Td>
                    <Td className="tabular-nums text-xs text-slate-600">
                      r{rs.draft_revision} · {rs.draft_rules.length}{" "}
                      {rs.draft_rules.length === 1 ? "rule" : "rules"}
                    </Td>
                    <Td>
                      {rs.active_version ? (
                        <Badge tone="success" dot>
                          v{rs.active_version.active_version_number} Active
                        </Badge>
                      ) : (
                        <Badge tone="neutral">Draft only</Badge>
                      )}
                    </Td>
                    <Td className="whitespace-nowrap text-xs text-slate-500">
                      {rs.active_version
                        ? `Pub ${formatIsoTimestamp(rs.active_version.published_at)}`
                        : `Upd ${formatIsoTimestamp(rs.updated_at)}`}
                    </Td>
                    <Td className="text-right">
                      <Button
                        size="sm"
                        variant="secondary"
                        onClick={() => onSelectRuleSet(rs.code)}
                      >
                        Open
                      </Button>
                    </Td>
                  </tr>
                ))}
              </TableBody>
            </DataTable>
          )}
        </CardContent>

        {!isLoading && !error && total > 0 ? (
          <div className="flex flex-wrap items-center justify-between gap-3 border-t border-slate-200 px-5 py-3 text-xs text-slate-600">
            <span className="tabular-nums">
              Showing {showingFrom}–{showingTo} of {total} rule sets
            </span>
            <div className="flex items-center gap-2">
              <Button
                size="sm"
                variant="secondary"
                disabled={!canGoPrev}
                onClick={() => setOffset(Math.max(0, offset - limit))}
                leftIcon={<ChevronLeft aria-hidden="true" className="h-3.5 w-3.5" />}
              >
                Previous
              </Button>
              <Button
                size="sm"
                variant="secondary"
                disabled={!canGoNext}
                onClick={() => setOffset(offset + limit)}
              >
                <span>Next</span>
                <ChevronRight aria-hidden="true" className="h-3.5 w-3.5" />
              </Button>
            </div>
          </div>
        ) : null}
      </Card>

      <CreateRuleSetModal
        isOpen={isCreateOpen}
        client={client}
        onClose={() => setIsCreateOpen(false)}
        onCreated={(created) => {
          setIsCreateOpen(false);
          onSelectRuleSet(created.code);
        }}
      />
    </div>
  );
}
