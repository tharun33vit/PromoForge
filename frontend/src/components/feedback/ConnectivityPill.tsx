import type { SystemConnectivitySnapshot } from "../../hooks/useSystemConnectivity";
import { Badge, type BadgeTone } from "../ui/Badge";

export interface ConnectivityIndicatorProps {
  connectivity: SystemConnectivitySnapshot;
  onSelectStatusView?: () => void;
}

export function deriveConnectivityPresentation(
  connectivity: Pick<SystemConnectivitySnapshot, "liveness" | "readiness" | "health">
): {
  tone: BadgeTone;
  label: string;
  detail: string;
} {
  if (connectivity.liveness === "checking" || connectivity.readiness === "checking") {
    return {
      tone: "neutral",
      label: "Checking backend…",
      detail: "Probing liveness and PostgreSQL readiness",
    };
  }

  if (connectivity.liveness === "unreachable") {
    return {
      tone: "error",
      label: "Backend Unreachable",
      detail: "GET /api/v1/health could not reach the API server",
    };
  }

  if (connectivity.readiness === "not_ready") {
    return {
      tone: "warning",
      label: "API Alive · DB Unavailable",
      detail: "Liveness 200 OK; PostgreSQL readiness returned 503",
    };
  }

  if (connectivity.readiness === "unreachable") {
    return {
      tone: "warning",
      label: "API Alive · Readiness Unknown",
      detail: "Liveness succeeded, readiness check failed",
    };
  }

  return {
    tone: "success",
    label: "API & DB Ready",
    detail: connectivity.health
      ? `Service ${connectivity.health.service} (${connectivity.health.environment})`
      : "Application live and PostgreSQL connected",
  };
}

export function ConnectivityPill({
  connectivity,
  onSelectStatusView,
}: ConnectivityIndicatorProps) {
  const presentation = deriveConnectivityPresentation(connectivity);

  return (
    <button
      type="button"
      onClick={onSelectStatusView}
      title={presentation.detail}
      className="inline-flex items-center rounded-full focus-visible:outline-none"
      aria-label={`Backend status: ${presentation.label}`}
    >
      <Badge tone={presentation.tone} dot className="px-3 py-1">
        {presentation.label}
      </Badge>
    </button>
  );
}
