import { AlertCircle, CheckCircle2, Info, AlertTriangle } from "lucide-react";
import type { ReactNode } from "react";
import { cn } from "../../lib/utils/cn";

export type BannerTone = "info" | "success" | "warning" | "error";

const TONE_STYLE: Record<
  BannerTone,
  { container: string; icon: string; title: string; body: string }
> = {
  info: {
    container: "border-blue-200 bg-blue-50",
    icon: "text-blue-600",
    title: "text-blue-900",
    body: "text-blue-800",
  },
  success: {
    container: "border-emerald-200 bg-emerald-50",
    icon: "text-emerald-600",
    title: "text-emerald-900",
    body: "text-emerald-800",
  },
  warning: {
    container: "border-amber-200 bg-amber-50",
    icon: "text-amber-600",
    title: "text-amber-900",
    body: "text-amber-800",
  },
  error: {
    container: "border-rose-200 bg-rose-50",
    icon: "text-rose-600",
    title: "text-rose-900",
    body: "text-rose-800",
  },
};

function BannerIcon({ tone, className }: { tone: BannerTone; className: string }) {
  switch (tone) {
    case "success":
      return <CheckCircle2 aria-hidden="true" className={className} />;
    case "warning":
      return <AlertTriangle aria-hidden="true" className={className} />;
    case "error":
      return <AlertCircle aria-hidden="true" className={className} />;
    case "info":
      return <Info aria-hidden="true" className={className} />;
  }
}

export interface StatusBannerProps {
  tone: BannerTone;
  title: string;
  message: string;
  action?: ReactNode;
  className?: string;
}

export function StatusBanner({
  tone,
  title,
  message,
  action,
  className,
}: StatusBannerProps) {
  const styles = TONE_STYLE[tone];
  return (
    <div
      role={tone === "error" ? "alert" : "status"}
      className={cn(
        "flex flex-wrap items-start justify-between gap-3 rounded-lg border px-4 py-3",
        styles.container,
        className
      )}
    >
      <div className="flex items-start gap-3">
        <BannerIcon tone={tone} className={cn("mt-0.5 h-4 w-4 shrink-0", styles.icon)} />
        <div>
          <p className={cn("text-sm font-medium", styles.title)}>{title}</p>
          <p className={cn("mt-0.5 text-xs leading-5", styles.body)}>{message}</p>
        </div>
      </div>
      {action ? <div className="shrink-0">{action}</div> : null}
    </div>
  );
}
