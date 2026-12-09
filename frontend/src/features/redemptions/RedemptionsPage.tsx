import { useState } from "react";
import { RefreshCw } from "lucide-react";
import { StatusBanner } from "../../components/feedback/StatusBanner";
import { Button } from "../../components/ui";
import { useRuleSetCatalog } from "../../hooks/useRuleSetCatalog";
import { ApiClient } from "../../lib/api";
import type { RedemptionResponse } from "../../types/api";
import { EligibilityCheckPanel } from "./EligibilityCheckPanel";
import { RedemptionLifecycleBanner } from "./RedemptionLifecycleBanner";
import { RedemptionLookupAndDetailsPanel } from "./RedemptionLookupAndDetailsPanel";
import { ReserveRedemptionPanel } from "./ReserveRedemptionPanel";

export interface RedemptionsPageProps {
  client: ApiClient;
}

export function RedemptionsPage({ client }: RedemptionsPageProps) {
  const {
    ruleSets,
    error: ruleSetsError,
    preferredRuleSetCode,
    reload: reloadRuleSets,
  } = useRuleSetCatalog(client);
  const [selectedRedemption, setSelectedRedemption] =
    useState<RedemptionResponse | null>(null);

  return (
    <div className="space-y-6">
      <RedemptionLifecycleBanner />

      {ruleSetsError ? (
        <StatusBanner
          tone="warning"
          title="Rule-set catalog unavailable"
          message={`${ruleSetsError} You can still enter any known rule_set_code manually in eligibility and reservation forms.`}
          action={
            <Button
              size="sm"
              variant="secondary"
              onClick={() => void reloadRuleSets()}
              leftIcon={<RefreshCw aria-hidden="true" className="h-3.5 w-3.5" />}
            >
              Retry
            </Button>
          }
        />
      ) : null}

      <EligibilityCheckPanel
        client={client}
        ruleSets={ruleSets}
        defaultRuleSetCode={preferredRuleSetCode}
      />

      <ReserveRedemptionPanel
        client={client}
        ruleSets={ruleSets}
        defaultRuleSetCode={preferredRuleSetCode}
        onInspectRedemption={(created) => setSelectedRedemption(created)}
      />

      <RedemptionLookupAndDetailsPanel
        client={client}
        selectedRedemption={selectedRedemption}
        onRedemptionUpdated={setSelectedRedemption}
      />
    </div>
  );
}
