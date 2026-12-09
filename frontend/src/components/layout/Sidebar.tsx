import {
  Activity,
  Calculator,
  Layers,
  LayoutDashboard,
  TicketCheck,
  X,
} from "lucide-react";
import type { MouseEvent } from "react";
import { APP_ROUTES, type AppRouteDefinition, type RouteId } from "../../app/router";
import { cn } from "../../lib/utils/cn";

const ROUTE_ICONS: Record<RouteId, typeof LayoutDashboard> = {
  overview: LayoutDashboard,
  "rule-sets": Layers,
  pricing: Calculator,
  redemptions: TicketCheck,
  "system-status": Activity,
};

export interface SidebarProps {
  currentRoute: AppRouteDefinition;
  isUnknownRoute?: boolean;
  isMobileOpen: boolean;
  onCloseMobile: () => void;
  onNavigate: (routeId: RouteId) => void;
}

export function Sidebar({
  currentRoute,
  isUnknownRoute = false,
  isMobileOpen,
  onCloseMobile,
  onNavigate,
}: SidebarProps) {
  const handleLinkClick = (
    event: MouseEvent<HTMLAnchorElement>,
    routeId: RouteId
  ) => {
    if (
      event.metaKey ||
      event.ctrlKey ||
      event.shiftKey ||
      event.altKey ||
      event.button !== 0
    ) {
      return;
    }
    event.preventDefault();
    onNavigate(routeId);
    onCloseMobile();
  };

  return (
    <>
      {isMobileOpen ? (
        <div
          aria-hidden="true"
          onClick={onCloseMobile}
          className="fixed inset-0 z-30 bg-slate-900/40 backdrop-blur-[1px] lg:hidden"
        />
      ) : null}

      <aside
        aria-label="Primary sidebar"
        className={cn(
          "fixed inset-y-0 left-0 z-40 flex w-64 shrink-0 flex-col border-r border-slate-200 bg-white transition-transform duration-200 ease-out lg:static lg:translate-x-0",
          isMobileOpen ? "translate-x-0" : "-translate-x-full"
        )}
      >
        <div className="flex h-16 items-center justify-between border-b border-slate-200 px-5">
          <div className="flex items-center gap-2.5">
            <span
              aria-hidden="true"
              className="flex h-8 w-8 items-center justify-center rounded-md bg-blue-700 text-xs font-semibold tracking-tight text-white"
            >
              PF
            </span>
            <div className="min-w-0">
              <p className="truncate text-xs font-semibold uppercase tracking-wider text-slate-900">
                Engine Console
              </p>
              <p className="truncate text-[11px] text-slate-500">
                Pricing &amp; Promotions
              </p>
            </div>
          </div>

          <button
            type="button"
            onClick={onCloseMobile}
            aria-label="Close navigation menu"
            className="rounded-md p-1.5 text-slate-500 hover:bg-slate-100 hover:text-slate-800 lg:hidden"
          >
            <X aria-hidden="true" className="h-4 w-4" />
          </button>
        </div>

        <nav aria-label="Main navigation" className="flex-1 space-y-1 px-3 py-4">
          {APP_ROUTES.map((route) => {
            const Icon = ROUTE_ICONS[route.id];
            const isActive = !isUnknownRoute && route.id === currentRoute.id;
            return (
              <a
                key={route.id}
                href={route.path}
                onClick={(event) => handleLinkClick(event, route.id)}
                aria-current={isActive ? "page" : undefined}
                className={cn(
                  "flex items-center gap-3 rounded-md border px-3 py-2 text-sm font-medium transition-colors",
                  isActive
                    ? "border-blue-200 bg-blue-50 text-blue-800"
                    : "border-transparent text-slate-600 hover:bg-slate-50 hover:text-slate-900"
                )}
              >
                <Icon
                  aria-hidden="true"
                  className={cn(
                    "h-4 w-4 shrink-0",
                    isActive ? "text-blue-700" : "text-slate-400"
                  )}
                />
                <span>{route.label}</span>
              </a>
            );
          })}
        </nav>

        <div className="border-t border-slate-200 px-4 py-3">
          <p className="text-[11px] font-medium uppercase tracking-wider text-slate-400">
            API Contract
          </p>
          <p className="mt-0.5 text-xs text-slate-600">
            REST v1 · Integer Minor Units
          </p>
        </div>
      </aside>
    </>
  );
}
