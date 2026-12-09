import { useCallback, useEffect, useRef, useState } from "react";
import { ApiClient, apiClient, isApiError } from "../lib/api";
import type { RuleSetDetailResponse } from "../types/api";

export interface RuleSetCatalogState {
  ruleSets: RuleSetDetailResponse[];
  isLoading: boolean;
  error: string | null;
  preferredRuleSetCode: string;
  reload: () => Promise<void>;
}

export function useRuleSetCatalog(
  client: ApiClient = apiClient
): RuleSetCatalogState {
  const [ruleSets, setRuleSets] = useState<RuleSetDetailResponse[]>([]);
  const [isLoading, setIsLoading] = useState<boolean>(true);
  const [error, setError] = useState<string | null>(null);

  const mountedRef = useRef(true);
  const abortRef = useRef<AbortController | null>(null);

  const reload = useCallback(async () => {
    abortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;

    if (mountedRef.current) {
      setIsLoading(true);
      setError(null);
    }

    try {
      const res = await client.listRuleSets(
        { limit: 200, offset: 0 },
        { signal: controller.signal }
      );
      if (!mountedRef.current || controller.signal.aborted) {
        return;
      }
      setRuleSets(res.rule_sets);
      setError(null);
    } catch (err) {
      if (!mountedRef.current || controller.signal.aborted) {
        return;
      }
      setRuleSets([]);
      setError(
        isApiError(err) ? err.message : "Unable to load rule-set list."
      );
    } finally {
      if (mountedRef.current && !controller.signal.aborted) {
        setIsLoading(false);
      }
    }
  }, [client]);

  useEffect(() => {
    mountedRef.current = true;
    void reload();
    return () => {
      mountedRef.current = false;
      abortRef.current?.abort();
    };
  }, [reload]);

  const preferredRuleSetCode =
    ruleSets.find((r) => r.active_version !== null)?.code ??
    ruleSets[0]?.code ??
    "default";

  return {
    ruleSets,
    isLoading,
    error,
    preferredRuleSetCode,
    reload,
  };
}
