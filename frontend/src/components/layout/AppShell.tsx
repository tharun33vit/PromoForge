import { useEffect, useState, type ReactNode } from "react";
import { useRouter } from "../../app/router";
import type { SystemConnectivitySnapshot } from "../../hooks/useSystemConnectivity";
import { StatusBanner } from "../feedback/StatusBanner";
import { Button } from "../ui/Button";
import { Header } from "./Header";
import { Sidebar } from "./Sidebar";

export interface AppShellProps {
  connectivity: SystemConnectivitySnapshot;
  isUnknownRoute?: boolean;
  children: ReactNode;
}

export function AppShell({
  connectivity,
  isUnknownRoute = false,
  children,
}: AppShellProps) {
  const { currentRoute, navigate } = useRouter();
  const [isMobileOpen, setIsMobileOpen] = useState(false);

  useEffect(() => {
    if (!isMobileOpen) {
      return;
    }
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setIsMobileOpen(false);
      }
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [isMobileOpen]);

  const showConnectivityAlert =
    connectivity.liveness === "unreachable" ||
    connectivity.readiness === "not_ready";

  return (
    <div className="flex min-h-screen bg-slate-50 text-slate-900">
      <a
        href="#main-workspace"
        className="sr-only focus:not-sr-only focus:fixed focus:left-4 focus:top-4 focus:z-50 focus:rounded-md focus:bg-white focus:px-3 focus:py-2 focus:text-xs focus:font-medium focus:text-blue-700 focus:shadow"
      >
        Skip to workspace content
      </a>

      <Sidebar
        currentRoute={currentRoute}
        isUnknownRoute={isUnknownRoute}
        isMobileOpen={isMobileOpen}
        onCloseMobile={() => setIsMobileOpen(false)}
        onNavigate={navigate}
      />

      <div className="flex min-w-0 flex-1 flex-col">
        <Header
          currentRoute={currentRoute}
          isUnknownRoute={isUnknownRoute}
          connectivity={connectivity}
          onOpenMobileMenu={() => setIsMobileOpen(true)}
          onNavigate={navigate}
        />

        <main
          id="main-workspace"
          className="mx-auto w-full max-w-7xl flex-1 px-4 py-6 sm:px-6 lg:px-8"
        >
          {showConnectivityAlert ? (
            <div aria-live="polite" className="mb-6">
              {connectivity.liveness === "unreachable" ? (
                <StatusBanner
                  tone="error"
                  title="PromoForge API unreachable"
                  message={`Unable to connect to ${connectivity.baseUrl}. Start the backend server or verify VITE_API_BASE_URL.`}
                  action={
                    <Button
                      size="sm"
                      variant="secondary"
                      onClick={() => void connectivity.refresh()}
                    >
                      Retry check
                    </Button>
                  }
                />
              ) : (
                <StatusBanner
                  tone="warning"
                  title="Application live, database not ready"
                  message="GET /api/v1/health is reachable, but GET /api/v1/ready returned 503 because PostgreSQL is unavailable."
                  action={
                    <Button
                      size="sm"
                      variant="secondary"
                      onClick={() => navigate("system-status")}
                    >
                      Inspect status
                    </Button>
                  }
                />
              )}
            </div>
          ) : null}

          {children}
        </main>
      </div>
    </div>
  );
}
