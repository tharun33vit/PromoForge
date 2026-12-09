import { Menu, RefreshCw } from "lucide-react";
import type { AppRouteDefinition, RouteId } from "../../app/router";
import type { SystemConnectivitySnapshot } from "../../hooks/useSystemConnectivity";
import { cn } from "../../lib/utils/cn";
import { ConnectivityPill } from "../feedback/ConnectivityPill";
import { Button } from "../ui/Button";

export interface HeaderProps {
  currentRoute: AppRouteDefinition;
  isUnknownRoute?: boolean;
  connectivity: SystemConnectivitySnapshot;
  onOpenMobileMenu: () => void;
  onNavigate: (routeId: RouteId) => void;
}

export function Header({
  currentRoute,
  isUnknownRoute = false,
  connectivity,
  onOpenMobileMenu,
  onNavigate,
}: HeaderProps) {
  const displayTitle = isUnknownRoute
    ? "Page Not Found"
    : currentRoute.sectionTitle;
  const breadcrumbLabel = isUnknownRoute
    ? "Not Found"
    : currentRoute.label;
  return (
    <header className="sticky top-0 z-20 border-b border-slate-200 bg-white">
      <div className="flex h-16 items-center justify-between gap-4 px-4 sm:px-6 lg:px-8">
        <div className="flex min-w-0 items-center gap-3">
          <button
            type="button"
            onClick={onOpenMobileMenu}
            aria-label="Open navigation menu"
            className="inline-flex items-center justify-center rounded-md border border-slate-200 p-2 text-slate-600 hover:bg-slate-50 hover:text-slate-900 lg:hidden"
          >
            <Menu aria-hidden="true" className="h-4 w-4" />
          </button>

          <div className="min-w-0">
            <div className="flex items-center gap-2 text-xs text-slate-500">
              <span className="font-semibold text-slate-900">PromoForge</span>
              <span aria-hidden="true" className="text-slate-300">
                /
              </span>
              <span className="truncate">{breadcrumbLabel}</span>
            </div>
            <h1 className="truncate text-base font-semibold tracking-tight text-slate-900 sm:text-lg">
              {displayTitle}
            </h1>
          </div>
        </div>

        <div className="flex shrink-0 items-center gap-2.5">
          <ConnectivityPill
            connectivity={connectivity}
            onSelectStatusView={() => onNavigate("system-status")}
          />
          <Button
            variant="ghost"
            size="sm"
            onClick={() => void connectivity.refresh()}
            aria-label="Refresh backend status"
            title="Refresh backend connectivity"
            leftIcon={
              <RefreshCw
                aria-hidden="true"
                className={cn(
                  "h-3.5 w-3.5",
                  connectivity.isLoading && "animate-spin"
                )}
              />
            }
          >
            <span className="hidden sm:inline">Refresh</span>
          </Button>
        </div>
      </div>
    </header>
  );
}
