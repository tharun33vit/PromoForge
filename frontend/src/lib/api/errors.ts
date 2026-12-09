import type { ApiErrorResponse } from "../../types/api";

export type ApiErrorKind =
  | "VALIDATION_ERROR"
  | "NOT_FOUND"
  | "CONFLICT"
  | "SERVICE_UNAVAILABLE"
  | "SERVER_ERROR"
  | "CLIENT_ERROR"
  | "NETWORK_ERROR"
  | "TIMEOUT_ERROR"
  | "INVALID_RESPONSE";

export class ApiError extends Error {
  readonly status: number | null;
  readonly code: string;
  readonly kind: ApiErrorKind;
  readonly details: unknown;
  readonly payload: unknown;

  constructor(params: {
    message: string;
    status: number | null;
    code: string;
    kind: ApiErrorKind;
    details?: unknown;
    payload?: unknown;
  }) {
    super(params.message);
    this.name = "ApiError";
    this.status = params.status;
    this.code = params.code;
    this.kind = params.kind;
    this.details = params.details ?? null;
    this.payload = params.payload ?? null;
  }
}

export function classifyHttpStatus(status: number): ApiErrorKind {
  if (status === 422) {
    return "VALIDATION_ERROR";
  }
  if (status === 404) {
    return "NOT_FOUND";
  }
  if (status === 409) {
    return "CONFLICT";
  }
  if (status === 503) {
    return "SERVICE_UNAVAILABLE";
  }
  if (status >= 500) {
    return "SERVER_ERROR";
  }
  return "CLIENT_ERROR";
}

function isErrorEnvelope(value: unknown): value is ApiErrorResponse {
  if (typeof value !== "object" || value === null || !("error" in value)) {
    return false;
  }
  const err = (value as { error: unknown }).error;
  return (
    typeof err === "object" &&
    err !== null &&
    "code" in err &&
    "message" in err &&
    typeof (err as { code: unknown }).code === "string" &&
    typeof (err as { message: unknown }).message === "string"
  );
}

export function buildHttpApiError(
  status: number,
  body: unknown,
  fallbackStatusText?: string
): ApiError {
  const kind = classifyHttpStatus(status);

  if (isErrorEnvelope(body)) {
    return new ApiError({
      message: body.error.message,
      status,
      code: body.error.code,
      kind,
      details: body.error.details ?? null,
      payload: body,
    });
  }

  // Handle /api/v1/ready returning 503 HealthResponse payload cleanly
  if (
    status === 503 &&
    typeof body === "object" &&
    body !== null &&
    "status" in body &&
    "database" in body
  ) {
    const dbStatus = String((body as { database: unknown }).database);
    return new ApiError({
      message: `Backend service not ready (database: ${dbStatus}).`,
      status,
      code: "READINESS_UNAVAILABLE",
      kind: "SERVICE_UNAVAILABLE",
      details: body,
      payload: body,
    });
  }

  return new ApiError({
    message:
      fallbackStatusText && fallbackStatusText.trim().length > 0
        ? `Request failed with HTTP ${status} (${fallbackStatusText}).`
        : `Request failed with HTTP ${status}.`,
    status,
    code: kind,
    kind,
    details: null,
    payload: body,
  });
}

export function isApiError(error: unknown): error is ApiError {
  return error instanceof ApiError;
}

export function extractApiValidationDetails(details: unknown): string[] {
  if (!Array.isArray(details)) {
    return [];
  }
  const messages: string[] = [];
  for (const item of details) {
    if (
      typeof item === "object" &&
      item !== null &&
      "msg" in item &&
      typeof (item as { msg: unknown }).msg === "string"
    ) {
      const loc =
        "loc" in item && Array.isArray((item as { loc: unknown }).loc)
          ? (item as { loc: unknown[] }).loc.map(String).join(".")
          : "field";
      messages.push(`${loc}: ${(item as { msg: string }).msg}`);
    }
  }
  return messages;
}
