import { useCallback, useEffect, useRef, useState } from "react";
import { ApiClient, apiClient, isApiError } from "../lib/api";
import type { RuleSetDetailResponse } from "../types/api";

export interface OverviewDataState {
  isLoading: boolean;
  error: string | null;
  errorStatus: number | null;
  totalRuleSets: number | null;
  activeRuleSetsCount: number | null;
  draftOnlyRuleSetsCount: number | null;
  ruleSets: RuleSetDetailResponse[];
  refresh: () => Promise<void>;
}

export function useOverviewData(client: ApiClient = apiClient): OverviewDataState {
  const [isLoading, setIsLoading] = useState<boolean>(true);
  const [error, setError] = useState<string | null>(null);
  const [errorStatus, setErrorStatus] = useState<number | null>(null);
  const [totalRuleSets, setTotalRuleSets] = useState<number | null>(null);
  const [activeRuleSetsCount, setActiveRuleSetsCount] = useState<number | null>(null);
  const [draftOnlyRuleSetsCount, setDraftOnlyRuleSetsCount] = useState<number | null>(
    null
  );
  const [ruleSets, setRuleSets] = useState<RuleSetDetailResponse[]>([]);

  const mountedRef = useRef(true);
  const abortRef = useRef<AbortController | null>(null);

  const load = useCallback(async () => {
    abortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;

    if (mountedRef.current) {
      setIsLoading(true);
      setError(null);
      setErrorStatus(null);
    }

    try {
      const response = await client.listRuleSets(
        { limit: 200, offset: 0 },
        { signal: controller.signal }
      );
      if (!mountedRef.current || controller.signal.aborted) {
        return;
      }

      const activeCount = response.rule_sets.filter(
        (item) => item.active_version !== null
      ).length;
      const draftOnlyCount = response.rule_sets.length - activeCount;

      setRuleSets(response.rule_sets);
      setTotalRuleSets(response.total);
      setActiveRuleSetsCount(
        response.total <= response.limit ? activeCount : activeCount
      );
      setDraftOnlyRuleSetsCount(
        response.total <= response.limit ? draftOnlyCount : draftOnlyCount
      );
      setError(null);
      setErrorStatus(null);
    } catch (err) {
      if (!mountedRef.current || controller.signal.aborted) {
        return;
      }
      setRuleSets([]);
      setTotalRuleSets(null);
      setActiveRuleSetsCount(null);
      setDraftOnlyRuleSetsCount(null);
      if (isApiError(err)) {
        setError(err.message);
        setErrorStatus(err.status);
      } else {
        setError("Unable to load rule-set summary from backend.");
        setErrorStatus(null);
      }
    } finally {
      if (mountedRef.current && !controller.signal.aborted) {
        setIsLoading(false);
      }
    }
  }, [client]);

  useEffect(() => {
    mountedRef.current = true;
    void load();
    return () => {
      mountedRef.current = false;
      abortRef.current?.abort();
    };
  }, [load]);

  return {
    isLoading,
    error,
    errorStatus,
    totalRuleSets,
    activeRuleSetsCount,
    draftOnlyRuleSetsCount,
    ruleSets,
    refresh: load,
  };
}
