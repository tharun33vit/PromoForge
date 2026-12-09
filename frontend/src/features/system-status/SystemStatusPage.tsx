import { Activity, Database, RefreshCw, Server } from "lucide-react";
import { StatusBanner } from "../../components/feedback/StatusBanner";
import {
  Badge,
  Button,
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "../../components/ui";
import type { SystemConnectivitySnapshot } from "../../hooks/useSystemConnectivity";
import { formatIsoTimestamp } from "../../lib/utils/format";

export interface SystemStatusPageProps {
  connectivity: SystemConnectivitySnapshot;
}

export function SystemStatusPage({ connectivity }: SystemStatusPageProps) {
  const {
    baseUrl,
    liveness,
    readiness,
    health,
    readyPayload,
    livenessError,
    readinessError,
    isLoading,
    lastCheckedAt,
    refresh,
  } = connectivity;

  const livenessBadge =
    liveness === "alive" ? (
      <Badge tone="success" dot>
        Alive (200 OK)
      </Badge>
    ) : liveness === "checking" ? (
      <Badge tone="neutral">Checking</Badge>
    ) : (
      <Badge tone="error" dot>
        Unreachable
      </Badge>
    );

  const readinessBadge =
    readiness === "ready" ? (
      <Badge tone="success" dot>
        Ready (200 OK)
      </Badge>
    ) : readiness === "not_ready" ? (
      <Badge tone="warning" dot>
        Unavailable (503)
      </Badge>
    ) : readiness === "checking" ? (
      <Badge tone="neutral">Checking</Badge>
    ) : (
      <Badge tone="error" dot>
        Unreachable
      </Badge>
    );

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <p className="text-sm text-slate-600">
            Configured API base URL:{" "}
            <code className="rounded border border-slate-200 bg-white px-2 py-0.5 font-mono text-xs text-slate-800">
              {baseUrl}
            </code>
          </p>
          <p className="mt-1 text-xs text-slate-500">
            Last verified: {formatIsoTimestamp(lastCheckedAt)}
          </p>
        </div>

        <Button
          variant="primary"
          size="md"
          onClick={() => void refresh()}
          disabled={isLoading}
          leftIcon={<RefreshCw aria-hidden="true" className="h-4 w-4" />}
        >
          {isLoading ? "Checking endpoints…" : "Run Connectivity Check"}
        </Button>
      </div>

      {liveness === "unreachable" ? (
        <StatusBanner
          tone="error"
          title="Backend Server Unreachable"
          message={
            livenessError ??
            "Requests to GET /api/v1/health failed before receiving an HTTP response."
          }
        />
      ) : readiness === "not_ready" ? (
        <StatusBanner
          tone="warning"
          title="Degraded Mode: Application Alive, PostgreSQL Unavailable"
          message={
            readinessError ??
            "GET /api/v1/health succeeded, while GET /api/v1/ready returned 503."
          }
        />
      ) : null}

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <Card>
          <CardHeader>
            <div className="flex items-center gap-2.5">
              <Server aria-hidden="true" className="h-4 w-4 text-blue-700" />
              <div>
                <CardTitle>Application Liveness</CardTitle>
                <CardDescription>
                  GET /api/v1/health — HTTP process responsiveness
                </CardDescription>
              </div>
            </div>
            {livenessBadge}
          </CardHeader>
          <CardContent>
            <dl className="divide-y divide-slate-100 text-sm">
              <div className="flex justify-between py-2.5">
                <dt className="text-slate-500">Liveness status</dt>
                <dd className="font-mono text-xs font-medium text-slate-900">
                  {health?.status ?? (liveness === "unreachable" ? "unreachable" : "checking")}
                </dd>
              </div>
              <div className="flex justify-between py-2.5">
                <dt className="text-slate-500">Service</dt>
                <dd className="font-medium text-slate-900">
                  {health?.service ?? "—"}
                </dd>
              </div>
              <div className="flex justify-between py-2.5">
                <dt className="text-slate-500">Environment</dt>
                <dd className="font-mono text-xs text-slate-800">
                  {health?.environment ?? "—"}
                </dd>
              </div>
              <div className="flex justify-between py-2.5">
                <dt className="text-slate-500">Light DB check (in /health)</dt>
                <dd className="font-mono text-xs text-slate-800">
                  {health?.database ?? "—"}
                </dd>
              </div>
            </dl>
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <div className="flex items-center gap-2.5">
              <Database aria-hidden="true" className="h-4 w-4 text-blue-700" />
              <div>
                <CardTitle>PostgreSQL Database Readiness</CardTitle>
                <CardDescription>
                  GET /api/v1/ready — Strict 200 vs 503 readiness gate
                </CardDescription>
              </div>
            </div>
            {readinessBadge}
          </CardHeader>
          <CardContent>
            <dl className="divide-y divide-slate-100 text-sm">
              <div className="flex justify-between py-2.5">
                <dt className="text-slate-500">Readiness state</dt>
                <dd className="font-mono text-xs font-medium text-slate-900">
                  {readyPayload?.status ??
                    (readiness === "unreachable" ? "unreachable" : "checking")}
                </dd>
              </div>
              <div className="flex justify-between py-2.5">
                <dt className="text-slate-500">PostgreSQL connectivity</dt>
                <dd className="font-mono text-xs text-slate-800">
                  {readyPayload?.database ?? "—"}
                </dd>
              </div>
              <div className="flex justify-between py-2.5">
                <dt className="text-slate-500">Cached active snapshots</dt>
                <dd className="tabular-nums font-medium text-slate-900">
                  {readyPayload?.cached_rule_sets ?? health?.cached_rule_sets ?? "—"}
                </dd>
              </div>
              <div className="flex justify-between py-2.5">
                <dt className="text-slate-500">Diagnostic note</dt>
                <dd className="text-right text-xs text-slate-600">
                  {readinessError ?? "PostgreSQL query SELECT 1 succeeded"}
                </dd>
              </div>
            </dl>
          </CardContent>
        </Card>
      </div>

      <Card>
        <CardHeader>
          <div className="flex items-center gap-2.5">
            <Activity aria-hidden="true" className="h-4 w-4 text-blue-700" />
            <div>
              <CardTitle>Runtime Services</CardTitle>
              <CardDescription>
                Background reservation expiration sweeper reported by health payload
              </CardDescription>
            </div>
          </div>
        </CardHeader>
        <CardContent>
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
            <div className="rounded-md border border-slate-200 bg-slate-50/70 p-4">
              <p className="text-xs font-medium text-slate-500">Sweeper Enabled</p>
              <p className="mt-1 font-mono text-sm font-semibold text-slate-900">
                {health === null ? "—" : health.sweeper_enabled ? "true" : "false"}
              </p>
            </div>
            <div className="rounded-md border border-slate-200 bg-slate-50/70 p-4">
              <p className="text-xs font-medium text-slate-500">Sweeper Task Active</p>
              <p className="mt-1 font-mono text-sm font-semibold text-slate-900">
                {health === null ? "—" : health.sweeper_running ? "running" : "stopped"}
              </p>
            </div>
            <div className="rounded-md border border-slate-200 bg-slate-50/70 p-4">
              <p className="text-xs font-medium text-slate-500">Environment Mode</p>
              <p className="mt-1 font-mono text-sm font-semibold text-slate-900">
                {health?.environment ?? "—"}
              </p>
            </div>
          </div>
        </CardContent>
      </Card>
    </div>
  );
}
