import { ArrowRight } from "lucide-react";
import {
  Badge,
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "../../components/ui";

const LIFECYCLE_STAGES = [
  {
    step: "1",
    title: "Eligibility Check",
    detail:
      "Read-only check verifying active published rule configuration and live 30-day locks. Never reserves a claim.",
  },
  {
    step: "2",
    title: "Reserve Hold",
    detail:
      "Acquires a short-TTL RESERVED hold enforced atomically by PostgreSQL advisory locks & GiST 30-day exclusion.",
  },
  {
    step: "3",
    title: "Confirm or Release",
    detail:
      "Confirm before expires_at to finalize the 30-day redemption lock, or release explicitly to free the customer hold. Expired holds are inactive.",
  },
] as const;

export function RedemptionLifecycleBanner() {
  return (
    <Card>
      <CardHeader>
        <div>
          <CardTitle>Once-Per-30-Days Redemption Lifecycle</CardTitle>
          <CardDescription>
            Eligibility Check → Reserve → Confirm / Release · All timestamps and
            state transitions are strictly governed by PostgreSQL.
          </CardDescription>
        </div>
        <Badge tone="info">Authoritative Backend State</Badge>
      </CardHeader>

      <CardContent>
        <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
          {LIFECYCLE_STAGES.map((stage, idx) => (
            <div
              key={stage.step}
              className="relative flex items-start gap-3 rounded-md border border-slate-200 bg-slate-50/70 p-3.5"
            >
              <span className="flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-blue-700 text-xs font-semibold text-white">
                {stage.step}
              </span>
              <div className="min-w-0">
                <div className="flex items-center gap-1.5">
                  <p className="text-xs font-semibold text-slate-900">
                    {stage.title}
                  </p>
                  {idx < LIFECYCLE_STAGES.length - 1 ? (
                    <ArrowRight
                      aria-hidden="true"
                      className="hidden h-3 w-3 text-slate-400 md:inline"
                    />
                  ) : null}
                </div>
                <p className="mt-1 text-xs leading-5 text-slate-600">
                  {stage.detail}
                </p>
              </div>
            </div>
          ))}
        </div>
      </CardContent>
    </Card>
  );
}
