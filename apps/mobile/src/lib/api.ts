import { ApiError, REQUEST_ID_HEADER } from "@gaia/shared/api/apiError";
import { getUserTimezone } from "@gaia/shared/api/timezone";
import { apiUrl, CLIENT_TYPE_HEADERS, CLOUD_API_ORIGIN } from "./constants";
import { currentSession, useSessionStore } from "./session";
import { deleteStoredSession } from "./session-storage";

export { ApiError };

interface Credentials {
  token?: string | null;
  devUser?: string | null;
}

export interface ApiRequestOptions {
  method?: "GET" | "POST" | "PUT" | "PATCH" | "DELETE";
  body?: unknown;
  origin?: string;
  signal?: AbortSignal;
  /** Pass explicit credentials for unauthenticated calls (e.g. claiming a QR code). */
  credentials?: Credentials;
  /** Skip the global sign-out on 401 (login attempts handle their own failure). */
  skipAuthFailure?: boolean;
  /** Abort the request after this many milliseconds with a reachable error. */
  timeoutMs?: number;
}

export function getApiOrigin(): string {
  return currentSession()?.origin ?? CLOUD_API_ORIGIN;
}

export function buildAuthHeaders(
  credentials?: Credentials,
): Record<string, string> {
  const session = currentSession();
  const token = credentials ? credentials.token : session?.token;
  const devUser = credentials ? credentials.devUser : session?.devUser;
  const headers: Record<string, string> = { Accept: "application/json" };
  if (token) headers.Authorization = `Bearer ${token}`;
  if (devUser) headers["X-Dev-User"] = devUser;
  return {
    ...headers,
    "x-timezone": getUserTimezone(),
    ...CLIENT_TYPE_HEADERS,
  };
}

export async function apiRequest<T = unknown>(
  path: string,
  options: ApiRequestOptions = {},
): Promise<T> {
  const {
    method = "GET",
    body,
    signal,
    credentials,
    skipAuthFailure = false,
    timeoutMs,
  } = options;
  const origin = options.origin ?? getApiOrigin();
  const headers = buildAuthHeaders(credentials);
  if (body !== undefined) headers["Content-Type"] = "application/json";

  const controller =
    timeoutMs !== undefined && !signal ? new AbortController() : null;
  const timer = controller
    ? setTimeout(() => controller.abort(), timeoutMs)
    : null;

  let response: Response;
  try {
    response = await fetch(apiUrl(path, origin), {
      method,
      headers,
      body: body === undefined ? undefined : JSON.stringify(body),
      signal: signal ?? controller?.signal,
    });
  } catch (error) {
    if ((error as { name?: string })?.name === "AbortError") {
      if (!controller) throw error;
      throw new ApiError(
        "Gaia did not answer in time. Check your connection and try again.",
        0,
      );
    }
    throw new ApiError(
      "Could not reach Gaia. Check your connection and try again.",
      0,
    );
  } finally {
    if (timer) clearTimeout(timer);
  }

  if (!response.ok) {
    if (response.status === 401 && !skipAuthFailure && !credentials) {
      await deleteStoredSession();
      useSessionStore.getState().setSignedOut();
    }
    const errorText = await response.text();
    let parsed: unknown = errorText;
    try {
      parsed = JSON.parse(errorText);
    } catch {
      // non-JSON error body; the envelope check reads the raw text
    }
    throw ApiError.fromBody(response.status, parsed, {
      requestId: response.headers.get(REQUEST_ID_HEADER) ?? undefined,
    });
  }

  if (response.status === 204) return undefined as T;
  const contentType = response.headers.get("content-type");
  if (contentType?.includes("application/json")) return response.json();
  return {} as T;
}

export const api = {
  get: <T = unknown>(path: string, options?: ApiRequestOptions) =>
    apiRequest<T>(path, { ...options, method: "GET" }),
  post: <T = unknown>(
    path: string,
    body?: unknown,
    options?: ApiRequestOptions,
  ) => apiRequest<T>(path, { ...options, method: "POST", body }),
  put: <T = unknown>(
    path: string,
    body?: unknown,
    options?: ApiRequestOptions,
  ) => apiRequest<T>(path, { ...options, method: "PUT", body }),
  patch: <T = unknown>(
    path: string,
    body?: unknown,
    options?: ApiRequestOptions,
  ) => apiRequest<T>(path, { ...options, method: "PATCH", body }),
  delete: <T = unknown>(
    path: string,
    body?: unknown,
    options?: ApiRequestOptions,
  ) => apiRequest<T>(path, { ...options, method: "DELETE", body }),
};
