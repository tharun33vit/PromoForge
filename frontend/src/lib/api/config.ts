export const DEFAULT_API_BASE_URL = "http://localhost:8000/api/v1";
export const DEFAULT_REQUEST_TIMEOUT_MS = 10_000;

export function normalizeBaseUrl(rawUrl: string | undefined): string {
  const trimmed = (rawUrl ?? "").trim();
  const base = trimmed.length > 0 ? trimmed : DEFAULT_API_BASE_URL;
  return base.replace(/\/+$/, "");
}

export function getApiBaseUrl(): string {
  return normalizeBaseUrl(import.meta.env.VITE_API_BASE_URL);
}
