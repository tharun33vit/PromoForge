import {
  ArrowRight,
  Calculator,
  Database,
  FileSearch,
  Layers,
  RefreshCw,
  Server,
  TicketCheck,
} from "lucide-react";
import type { NavigateOptions, RouteId } from "../../app/router";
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
  StatCard,
  TableBody,
  TableHead,
  Td,
  Th,
} from "../../components/ui";
import type { OverviewDataState } from "../../hooks/useOverviewData";
import type { SystemConnectivitySnapshot } from "../../hooks/useSystemConnectivity";
import { formatIsoTimestamp } from "../../lib/utils/format";

export interface OverviewPageProps {
  connectivity: SystemConnectivitySnapshot;
  overview: OverviewDataState;
  onNavigate: (routeId: RouteId, options?: NavigateOptions) => void;
}

const WORKFLOW_CARDS: ReadonlyArray<{
  routeId: RouteId;
  title: string;
  description: string;
  cta: string;
  icon: typeof Layers;
}> = [
  {
    routeId: "rule-sets",
    title: "Rule Sets",
    description:
      "Author draft promotion rules, manage optimistic revisions, and publish SHA-256 immutable snapshots.",
    cta: "Open Rule Sets",
    icon: Layers,
  },
  {
    routeId: "pricing",
    title: "Pricing Simulator",
    description:
      "Build multi-line carts, inspect exact Branch-and-Bound optimal pricing, allocation, and replay.",
    cta: "Open Simulator",
    icon: Calculator,
  },
  {
    routeId: "redemptions",
    title: "Redemptions",
    description:
      "Inspect once-per-30-days customer eligibility and manage RESERVED, CONFIRMED, and RELEASED claims.",
    cta: "Open Redemptions",
    icon: TicketCheck,
  },
  {
    routeId: "system-status",
    title: "API / System Status",
    description:
      "Monitor FastAPI liveness (/health), PostgreSQL readiness (/ready), snapshot cache, and sweeper health.",
    cta: "Inspect Status",
    icon: Server,
  },
];

export function OverviewPage({
  connectivity,
  overview,
  onNavigate,
}: OverviewPageProps) {
  const readinessBadge = (() => {
    if (connectivity.liveness === "checking" || connectivity.readiness === "checking") {
      return <Badge tone="neutral">Checking</Badge>;
    }
    if (connectivity.liveness === "unreachable") {
      return <Badge tone="error">API Offline</Badge>;
    }
    if (connectivity.readiness === "ready") {
      return <Badge tone="success">Ready</Badge>;
    }
    return <Badge tone="warning">Degraded</Badge>;
  })();

  const readinessValue = (() => {
    if (connectivity.liveness === "unreachable") {
      return "Unreachable";
    }
    if (connectivity.readiness === "ready") {
      return "Ready (200)";
    }
    if (connectivity.readiness === "not_ready") {
      return "DB Offline (503)";
    }
    if (connectivity.liveness === "checking") {
      return "Checking…";
    }
    return "Unknown";
  })();

  return (
    <div className="space-y-6">
      {/* KPI row — only real API metrics, never fabricated */}
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <StatCard
          label="Total Rule Sets"
          value={
            overview.error
              ? "—"
              : overview.totalRuleSets !== null
                ? overview.totalRuleSets
                : "—"
          }
          isLoading={overview.isLoading}
          helper="Persisted rule-set workspaces via GET /api/v1/rule-sets"
          badge={<Badge tone="info">Catalog</Badge>}
        />

        <StatCard
          label="Active Rule Sets"
          value={
            overview.error
              ? "—"
              : overview.activeRuleSetsCount !== null
                ? overview.activeRuleSetsCount
                : "—"
          }
          isLoading={overview.isLoading}
          helper={
            overview.draftOnlyRuleSetsCount !== null && !overview.error
              ? `${overview.draftOnlyRuleSetsCount} draft-only (unpublished)`
              : "Rule sets with an active published snapshot"
          }
          badge={<Badge tone="success">Published</Badge>}
        />

        <StatCard
          label="Cached Snapshots"
          value={
            connectivity.health !== null
              ? connectivity.health.cached_rule_sets
              : "—"
          }
          isLoading={connectivity.liveness === "checking"}
          helper="In-memory compiled rule sets reported by /api/v1/health"
          badge={<Badge tone="neutral">Memory</Badge>}
        />

        <StatCard
          label="Backend Readiness"
          value={readinessValue}
          isLoading={
            connectivity.liveness === "checking" &&
            connectivity.readiness === "checking"
          }
          helper={
            connectivity.health
              ? `Liveness: ${connectivity.health.status} · DB: ${connectivity.readyPayload?.database ?? connectivity.health.database}`
              : "Probing /health and /ready"
          }
          badge={readinessBadge}
        />
      </div>

      {/* Quick navigation */}
      <section aria-labelledby="quick-workflows-heading" className="space-y-3">
        <div className="flex items-center justify-between">
          <h2
            id="quick-workflows-heading"
            className="text-sm font-semibold text-slate-900"
          >
            Engine Workflows
          </h2>
          <span className="text-xs text-slate-500">
            Foundation shell connected to PromoForge REST v1
          </span>
        </div>

        <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-4">
          {WORKFLOW_CARDS.map((card) => {
            const Icon = card.icon;
            return (
              <Card key={card.routeId} className="flex flex-col justify-between p-5">
                <div>
                  <div className="flex h-9 w-9 items-center justify-center rounded-md border border-slate-200 bg-slate-50 text-blue-700">
                    <Icon aria-hidden="true" className="h-4 w-4" />
                  </div>
                  <h3 className="mt-3 text-sm font-semibold text-slate-900">
                    {card.title}
                  </h3>
                  <p className="mt-1 text-xs leading-5 text-slate-500">
                    {card.description}
                  </p>
                </div>

                <div className="mt-4 pt-2">
                  <Button
                    variant="secondary"
                    size="sm"
                    onClick={() => onNavigate(card.routeId)}
                    className="w-full justify-between"
                  >
                    <span>{card.cta}</span>
                    <ArrowRight aria-hidden="true" className="h-3.5 w-3.5" />
                  </Button>
                </div>
              </Card>
            );
          })}
        </div>
      </section>

      {/* Rule Sets directory preview + honest Recent Pricing Activity card */}
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-3">
        <Card className="lg:col-span-2">
          <CardHeader>
            <div>
              <CardTitle>Rule-Set Workspaces</CardTitle>
              <CardDescription>
                Live listing from GET /api/v1/rule-sets showing draft revision and
                published version pointer.
              </CardDescription>
            </div>
            <Button
              size="sm"
              variant="secondary"
              onClick={() => void overview.refresh()}
              leftIcon={<RefreshCw aria-hidden="true" className="h-3.5 w-3.5" />}
            >
              Reload
            </Button>
          </CardHeader>

          <CardContent className="p-0">
            {overview.isLoading ? (
              <LoadingState label="Fetching rule sets from backend…" />
            ) : overview.error ? (
              <div className="p-5">
                <StatusBanner
                  tone="error"
                  title="Could not load rule sets"
                  message={overview.error}
                  action={
                    <Button
                      size="sm"
                      variant="secondary"
                      onClick={() => void overview.refresh()}
                    >
                      Retry
                    </Button>
                  }
                />
              </div>
            ) : overview.ruleSets.length === 0 ? (
              <EmptyState
                icon={<Database aria-hidden="true" className="h-5 w-5" />}
                title="No rule sets configured yet"
                description="PostgreSQL returned zero rule sets. Rule-set authoring workflows will land in Phase 6B, or rule sets can be created via POST /api/v1/rule-sets."
              />
            ) : (
              <DataTable>
                <TableHead>
                  <tr>
                    <Th>Code</Th>
                    <Th>Name</Th>
                    <Th>Currency</Th>
                    <Th>Draft Rev</Th>
                    <Th>Active Snapshot</Th>
                    <Th>Updated</Th>
                  </tr>
                </TableHead>
                <TableBody>
                  {overview.ruleSets.slice(0, 8).map((rs) => (
                    <tr key={rs.id} className="hover:bg-slate-50/80">
                      <Td>
                        <button
                          type="button"
                          onClick={() =>
                            onNavigate("rule-sets", { ruleSetCode: rs.code })
                          }
                          className="font-mono text-xs font-semibold text-blue-700 hover:underline"
                        >
                          {rs.code}
                        </button>
                      </Td>
                      <Td className="text-sm text-slate-800">{rs.name}</Td>
                      <Td className="font-mono text-xs">{rs.currency}</Td>
                      <Td className="tabular-nums text-xs">
                        r{rs.draft_revision}
                      </Td>
                      <Td>
                        {rs.active_version ? (
                          <Badge tone="success">
                            v{rs.active_version.active_version_number}
                          </Badge>
                        ) : (
                          <Badge tone="neutral">Draft only</Badge>
                        )}
                      </Td>
                      <Td className="whitespace-nowrap text-xs text-slate-500">
                        {formatIsoTimestamp(rs.updated_at)}
                      </Td>
                    </tr>
                  ))}
                </TableBody>
              </DataTable>
            )}
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <div>
              <CardTitle>Recent Pricing Activity</CardTitle>
              <CardDescription>
                Quote lookup &amp; deterministic audit replay status
              </CardDescription>
            </div>
          </CardHeader>
          <CardContent>
            <EmptyState
              icon={<FileSearch aria-hidden="true" className="h-5 w-5" />}
              title="No global quote feed endpoint"
              description="The backend stores immutable quotes by quote_id for exact replay (GET /api/v1/pricing/quotes/{quote_id}/replay) rather than exposing a global quote-history list endpoint."
              action={
                <Button
                  size="sm"
                  variant="secondary"
                  onClick={() => onNavigate("pricing")}
                >
                  Go to Pricing Simulator
                </Button>
              }
            />
          </CardContent>
        </Card>
      </div>
    </div>
  );
}
