import { Compass } from "lucide-react";
import { EmptyState } from "../components/feedback/StateViews";
import { AppShell } from "../components/layout/AppShell";
import { Button, Card, CardContent } from "../components/ui";
import { OverviewPage } from "../features/dashboard/OverviewPage";
import { PricingSimulatorPage } from "../features/pricing/PricingSimulatorPage";
import { RedemptionsPage } from "../features/redemptions/RedemptionsPage";
import { RuleSetDetailPage } from "../features/rule-sets/RuleSetDetailPage";
import { RuleSetsListPage } from "../features/rule-sets/RuleSetsListPage";
import { SystemStatusPage } from "../features/system-status/SystemStatusPage";
import { useOverviewData } from "../hooks/useOverviewData";
import { useSystemConnectivity } from "../hooks/useSystemConnectivity";
import { ApiClient, apiClient } from "../lib/api";
import { RouterProvider, useRouter, type RouteId } from "./router";

export interface AppContentProps {
  client: ApiClient;
  pollIntervalMs?: number | null;
}

function AppWorkspace({ client, pollIntervalMs }: AppContentProps) {
  const { currentRoute, selectedRuleSetCode, unknownPath, navigate } =
    useRouter();
  const connectivity = useSystemConnectivity(client, { pollIntervalMs });
  const overview = useOverviewData(client);

  const renderSection = () => {
    if (unknownPath) {
      return (
        <Card>
          <CardContent>
            <EmptyState
              icon={<Compass aria-hidden="true" className="h-5 w-5" />}
              title="Page Not Found"
              description={`The route '${unknownPath}' does not match any PromoForge workspace view.`}
              action={
                <div className="flex flex-wrap justify-center gap-2">
                  <Button
                    variant="primary"
                    size="sm"
                    onClick={() => navigate("overview")}
                  >
                    Return to Overview
                  </Button>
                  <Button
                    variant="secondary"
                    size="sm"
                    onClick={() => navigate("rule-sets")}
                  >
                    Open Rule Sets
                  </Button>
                </div>
              }
            />
          </CardContent>
        </Card>
      );
    }

    switch (currentRoute.id) {
      case "overview":
        return (
          <OverviewPage
            connectivity={connectivity}
            overview={overview}
            onNavigate={navigate}
          />
        );
      case "rule-sets":
        if (selectedRuleSetCode) {
          return (
            <RuleSetDetailPage
              client={client}
              ruleSetCode={selectedRuleSetCode}
              onBackToList={() => navigate("rule-sets")}
            />
          );
        }
        return (
          <RuleSetsListPage
            client={client}
            onSelectRuleSet={(code) =>
              navigate("rule-sets", { ruleSetCode: code })
            }
          />
        );
      case "pricing":
        return <PricingSimulatorPage client={client} />;
      case "redemptions":
        return <RedemptionsPage client={client} />;
      case "system-status":
        return <SystemStatusPage connectivity={connectivity} />;
    }
  };

  return (
    <AppShell
      connectivity={connectivity}
      isUnknownRoute={Boolean(unknownPath)}
    >
      {renderSection()}
    </AppShell>
  );
}

export interface PromoForgeAppProps {
  client?: ApiClient;
  initialRouteId?: RouteId;
  initialRuleSetCode?: string | null;
  pollIntervalMs?: number | null;
}

export default function App({
  client = apiClient,
  initialRouteId,
  initialRuleSetCode = null,
  pollIntervalMs = 30_000,
}: PromoForgeAppProps) {
  return (
    <RouterProvider
      initialRouteId={initialRouteId}
      initialRuleSetCode={initialRuleSetCode}
    >
      <AppWorkspace client={client} pollIntervalMs={pollIntervalMs} />
    </RouterProvider>
  );
}
