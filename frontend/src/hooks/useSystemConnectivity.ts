import { useCallback, useEffect, useRef, useState } from "react";
import { ApiClient, apiClient, isApiError } from "../lib/api";
import type { HealthResponse } from "../types/api";

export type LivenessState = "checking" | "alive" | "unreachable";
export type ReadinessState = "checking" | "ready" | "not_ready" | "unreachable";

export interface SystemConnectivitySnapshot {
  baseUrl: string;
  liveness: LivenessState;
  readiness: ReadinessState;
  health: HealthResponse | null;
  readyPayload: HealthResponse | null;
  livenessError: string | null;
  readinessError: string | null;
  isLoading: boolean;
  lastCheckedAt: string | null;
  refresh: () => Promise<void>;
}

function isReadyPayload(value: unknown): value is HealthResponse {
  return (
    typeof value === "object" &&
    value !== null &&
    "status" in value &&
    "database" in value
  );
}

export function useSystemConnectivity(
  client: ApiClient = apiClient,
  options: { pollIntervalMs?: number | null } = {}
): SystemConnectivitySnapshot {
  const { pollIntervalMs = 30_000 } = options;
  const [liveness, setLiveness] = useState<LivenessState>("checking");
  const [readiness, setReadiness] = useState<ReadinessState>("checking");
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [readyPayload, setReadyPayload] = useState<HealthResponse | null>(null);
  const [livenessError, setLivenessError] = useState<string | null>(null);
  const [readinessError, setReadinessError] = useState<string | null>(null);
  const [isLoading, setIsLoading] = useState<boolean>(true);
  const [lastCheckedAt, setLastCheckedAt] = useState<string | null>(null);

  const mountedRef = useRef(true);
  const abortRef = useRef<AbortController | null>(null);

  const runCheck = useCallback(async () => {
    abortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;

    if (mountedRef.current) {
      setIsLoading(true);
    }

    const [healthOutcome, readyOutcome] = await Promise.allSettled([
      client.getHealth({ signal: controller.signal }),
      client.getReady({ signal: controller.signal }),
    ]);

    if (!mountedRef.current || controller.signal.aborted) {
      return;
    }

    if (healthOutcome.status === "fulfilled") {
      setLiveness("alive");
      setHealth(healthOutcome.value);
      setLivenessError(null);
    } else {
      const err = healthOutcome.reason;
      setLiveness("unreachable");
      setHealth(null);
      setLivenessError(
        isApiError(err) ? err.message : "Unable to reach backend liveness probe."
      );
    }

    if (readyOutcome.status === "fulfilled") {
      setReadiness("ready");
      setReadyPayload(readyOutcome.value);
      setReadinessError(null);
    } else {
      const err = readyOutcome.reason;
      if (isApiError(err) && err.status === 503) {
        setReadiness("not_ready");
        setReadyPayload(isReadyPayload(err.payload) ? err.payload : null);
        setReadinessError(err.message);
      } else {
        setReadiness("unreachable");
        setReadyPayload(null);
        setReadinessError(
          isApiError(err) ? err.message : "Unable to verify readiness probe."
        );
      }
    }

    setLastCheckedAt(new Date().toISOString());
    setIsLoading(false);
  }, [client]);

  useEffect(() => {
    mountedRef.current = true;
    void runCheck();

    let intervalId: number | undefined;
    if (pollIntervalMs !== null && pollIntervalMs > 0) {
      intervalId = window.setInterval(() => {
        void runCheck();
      }, pollIntervalMs);
    }

    return () => {
      mountedRef.current = false;
      abortRef.current?.abort();
      if (intervalId !== undefined) {
        window.clearInterval(intervalId);
      }
    };
  }, [pollIntervalMs, runCheck]);

  return {
    baseUrl: client.baseUrl,
    liveness,
    readiness,
    health,
    readyPayload,
    livenessError,
    readinessError,
    isLoading,
    lastCheckedAt,
    refresh: runCheck,
  };
}
