import type { ReactNode } from "react";
import { cn } from "../../lib/utils/cn";
import { Card } from "./Card";

export interface StatCardProps {
  label: string;
  value: ReactNode;
  helper?: ReactNode;
  badge?: ReactNode;
  isLoading?: boolean;
  className?: string;
}

export function StatCard({
  label,
  value,
  helper,
  badge,
  isLoading = false,
  className,
}: StatCardProps) {
  return (
    <Card className={cn("p-5", className)}>
      <div className="flex items-start justify-between gap-2">
        <span className="text-xs font-medium uppercase tracking-wide text-slate-500">
          {label}
        </span>
        {badge}
      </div>
      <div className="mt-2.5">
        {isLoading ? (
          <div
            aria-label={`Loading ${label}`}
            className="h-7 w-20 animate-pulse rounded bg-slate-200"
          />
        ) : (
          <div className="tabular-nums text-2xl font-semibold tracking-tight text-slate-900">
            {value}
          </div>
        )}
      </div>
      {helper ? (
        <p className="mt-1.5 text-xs text-slate-500">{helper}</p>
      ) : null}
    </Card>
  );
}
