import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useState,
  type ReactNode,
} from "react";

export type RouteId =
  | "overview"
  | "rule-sets"
  | "pricing"
  | "redemptions"
  | "system-status";

export interface AppRouteDefinition {
  id: RouteId;
  path: string;
  label: string;
  sectionTitle: string;
  subtitle: string;
}

export interface RouterLocationState {
  route: AppRouteDefinition;
  ruleSetCode: string | null;
  unknownPath: string | null;
}

export const APP_ROUTES: readonly AppRouteDefinition[] = [
  {
    id: "overview",
    path: "/",
    label: "Overview",
    sectionTitle: "Overview",
    subtitle: "Workspace summary, rule-set catalog status, and backend readiness.",
  },
  {
    id: "rule-sets",
    path: "/rule-sets",
    label: "Rule Sets",
    sectionTitle: "Rule Sets",
    subtitle: "Rule definitions, optimistic drafts, SHA-256 versions, and publishing.",
  },
  {
    id: "pricing",
    path: "/pricing",
    label: "Pricing Simulator",
    sectionTitle: "Pricing Simulator",
    subtitle: "Cart modeling, exact optimization quotes, traces, and replay checks.",
  },
  {
    id: "redemptions",
    path: "/redemptions",
    label: "Redemptions",
    sectionTitle: "Redemptions",
    subtitle: "Once-per-30-days customer eligibility, holds, confirmations, and releases.",
  },
  {
    id: "system-status",
    path: "/system-status",
    label: "API / System Status",
    sectionTitle: "API / System Status",
    subtitle: "Live application liveness, PostgreSQL readiness, and background services.",
  },
] as const;

export function getRouteById(id: RouteId): AppRouteDefinition {
  return APP_ROUTES.find((route) => route.id === id) ?? APP_ROUTES[0];
}

export function resolveLocationFromPath(pathname: string): RouterLocationState {
  const normalized = pathname.replace(/\/+$/, "") || "/";

  // Support /rulesets alias alongside canonical /rule-sets
  if (normalized === "/rulesets") {
    return {
      route: getRouteById("rule-sets"),
      ruleSetCode: null,
      unknownPath: null,
    };
  }

  for (const prefix of ["/rule-sets/", "/rulesets/"]) {
    if (normalized.startsWith(prefix)) {
      const rawCode = normalized.slice(prefix.length);
      if (rawCode.length > 0 && !rawCode.includes("/")) {
        try {
          const decoded = decodeURIComponent(rawCode).trim();
          if (decoded.length > 0) {
            return {
              route: getRouteById("rule-sets"),
              ruleSetCode: decoded,
              unknownPath: null,
            };
          }
        } catch {
          return {
            route: getRouteById("overview"),
            ruleSetCode: null,
            unknownPath: normalized,
          };
        }
      }
      return {
        route: getRouteById("overview"),
        ruleSetCode: null,
        unknownPath: normalized,
      };
    }
  }

  const exactRoute = APP_ROUTES.find((route) => route.path === normalized);
  if (exactRoute) {
    return {
      route: exactRoute,
      ruleSetCode: null,
      unknownPath: null,
    };
  }

  return {
    route: getRouteById("overview"),
    ruleSetCode: null,
    unknownPath: normalized,
  };
}

export interface NavigateOptions {
  ruleSetCode?: string | null;
}

interface RouterContextValue {
  currentRoute: AppRouteDefinition;
  selectedRuleSetCode: string | null;
  unknownPath: string | null;
  navigate: (routeId: RouteId, options?: NavigateOptions) => void;
}

const RouterContext = createContext<RouterContextValue | null>(null);

export function RouterProvider({
  initialRouteId,
  initialRuleSetCode = null,
  children,
}: {
  initialRouteId?: RouteId;
  initialRuleSetCode?: string | null;
  children: ReactNode;
}) {
  const [locationState, setLocationState] = useState<RouterLocationState>(() => {
    if (initialRouteId) {
      return {
        route: getRouteById(initialRouteId),
        ruleSetCode: initialRouteId === "rule-sets" ? initialRuleSetCode : null,
        unknownPath: null,
      };
    }
    return resolveLocationFromPath(window.location.pathname);
  });

  const navigate = useCallback(
    (routeId: RouteId, options: NavigateOptions = {}) => {
      const nextRoute = getRouteById(routeId);
      const nextCode =
        routeId === "rule-sets" && options.ruleSetCode
          ? options.ruleSetCode.trim()
          : null;
      const targetPath =
        nextCode !== null
          ? `/rule-sets/${encodeURIComponent(nextCode)}`
          : nextRoute.path;

      setLocationState({
        route: nextRoute,
        ruleSetCode: nextCode,
        unknownPath: null,
      });

      if (window.location.pathname !== targetPath) {
        window.history.pushState(
          { routeId: nextRoute.id, ruleSetCode: nextCode },
          "",
          targetPath
        );
      }
    },
    []
  );

  useEffect(() => {
    const handlePopState = () => {
      setLocationState(resolveLocationFromPath(window.location.pathname));
    };
    window.addEventListener("popstate", handlePopState);
    return () => {
      window.removeEventListener("popstate", handlePopState);
    };
  }, []);

  return (
    <RouterContext.Provider
      value={{
        currentRoute: locationState.route,
        selectedRuleSetCode: locationState.ruleSetCode,
        unknownPath: locationState.unknownPath,
        navigate,
      }}
    >
      {children}
    </RouterContext.Provider>
  );
}

export function useRouter(): RouterContextValue {
  const ctx = useContext(RouterContext);
  if (!ctx) {
    throw new Error("useRouter must be used inside a RouterProvider");
  }
  return ctx;
}
