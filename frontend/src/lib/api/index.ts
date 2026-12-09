export { ApiClient, apiClient } from "./client";
export type { ApiClientConfig, RequestOptions } from "./client";
export {
  DEFAULT_API_BASE_URL,
  DEFAULT_REQUEST_TIMEOUT_MS,
  getApiBaseUrl,
  normalizeBaseUrl,
} from "./config";
export {
  ApiError,
  classifyHttpStatus,
  extractApiValidationDetails,
  isApiError,
} from "./errors";
export type { ApiErrorKind } from "./errors";
