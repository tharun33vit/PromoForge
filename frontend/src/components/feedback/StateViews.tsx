import type { ReactNode } from "react";
import { Loader2 } from "lucide-react";

export function LoadingState({
  label = "Loading workspace data…",
}: {
  label?: string;
}) {
  return (
    <div
      role="status"
      aria-live="polite"
      className="flex items-center justify-center gap-2.5 py-10 text-sm text-slate-500"
    >
      <Loader2 aria-hidden="true" className="h-4 w-4 animate-spin text-blue-600" />
      <span>{label}</span>
    </div>
  );
}

export function EmptyState({
  title,
  description,
  icon,
  action,
}: {
  title: string;
  description: string;
  icon?: ReactNode;
  action?: ReactNode;
}) {
  return (
    <div className="flex flex-col items-center justify-center px-4 py-10 text-center">
      {icon ? (
        <div className="mb-3 flex h-10 w-10 items-center justify-center rounded-full border border-slate-200 bg-slate-50 text-slate-500">
          {icon}
        </div>
      ) : null}
      <h3 className="text-sm font-medium text-slate-900">{title}</h3>
      <p className="mt-1 max-w-md text-xs leading-5 text-slate-500">
        {description}
      </p>
      {action ? <div className="mt-4">{action}</div> : null}
    </div>
  );
}
