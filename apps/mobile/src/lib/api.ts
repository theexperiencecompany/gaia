import { ApiError, REQUEST_ID_HEADER } from "@gaia/shared/api/apiError";
import { getUserTimezone } from "@gaia/shared/api/timezone";
import { File } from "expo-file-system";
import { apiUrl, CLIENT_TYPE_HEADERS, CLOUD_API_ORIGIN } from "./constants";
import { hold } from "./holds";
import { currentSession, isSamePerson } from "./session";
import { endRefusedSession } from "./session-storage";

export { ApiError };

const HTTP_UNAUTHORIZED = 401;

interface Credentials {
  token?: string | null;
}

/** A file on this phone to upload. */
export interface UploadedFile {
  uri: string;
  name: string;
  type: string;
}

type FormFields = Record<string, string | UploadedFile | null | undefined>;

export interface ApiRequestOptions {
  method?: "GET" | "POST" | "PUT" | "PATCH" | "DELETE";
  body?: unknown;
  /** Sent as a form instead of a JSON body; empty fields are left out. */
  form?: FormFields;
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
  const headers: Record<string, string> = { Accept: "application/json" };
  if (token) headers.Authorization = `Bearer ${token}`;
  return {
    ...headers,
    "x-timezone": getUserTimezone(),
    ...CLIENT_TYPE_HEADERS,
  };
}

// Expo's fetch reads a part's bytes itself and refuses React Native's `{ uri }` files.
const filePart = ({ uri, name, type }: UploadedFile) => ({
  name,
  type,
  bytes: () => new File(uri).bytes(),
});

/**
 * How to load a file by the address the server gave it. A self-hosted server's own
 * files are paths on it and private, so they take the session; no other host gets it.
 */
export function fileSource(url: string) {
  const origin = getApiOrigin();
  const uri = url.startsWith("/") ? `${origin}${url}` : url;
  return uri.startsWith(`${origin}/`)
    ? { uri, headers: buildAuthHeaders() }
    : { uri };
}

function toFormData(fields: FormFields) {
  const form = new FormData();
  for (const [name, value] of Object.entries(fields)) {
    if (!value) continue;
    const part = typeof value === "string" ? value : filePart(value);
    // FormData is typed for browsers, which know no part that reads itself.
    form.append(name, part as string);
  }
  return form;
}

function requestBody({ form, body }: ApiRequestOptions) {
  if (form) return toFormData(form);
  return body === undefined ? undefined : JSON.stringify(body);
}

const NEVER = new Promise<never>(() => undefined);

/**
 * Ask the server. A request made as the signed-in person never answers, not even with an
 * error, once someone else or no one is signed in: whoever waits for it would store, show
 * or undo the last person's data on the next one's screens. Explicit credentials are exempt.
 */
export async function apiRequest<T = unknown>(
  path: string,
  options: ApiRequestOptions = {},
): Promise<T> {
  if (options.credentials) return send<T>(path, options);
  const asked = currentSession();
  try {
    const answer = await send<T>(path, options);
    return isSamePerson(asked, currentSession()) ? answer : NEVER;
  } catch (error) {
    if (!isSamePerson(asked, currentSession())) return NEVER;
    if (
      asked &&
      error instanceof ApiError &&
      error.status === HTTP_UNAUTHORIZED &&
      !options.skipAuthFailure
    )
      await endRefusedSession(asked.token);
    throw error;
  }
}

async function send<T>(path: string, options: ApiRequestOptions): Promise<T> {
  // A change cut off half way may or may not have reached the server.
  const letGo = options.method && options.method !== "GET" ? hold() : null;
  try {
    return await request<T>(path, options);
  } finally {
    letGo?.();
  }
}

async function request<T>(
  path: string,
  options: ApiRequestOptions,
): Promise<T> {
  const { signal, timeoutMs } = options;
  if (signal || timeoutMs === undefined)
    return exchange<T>(path, options, signal);

  const controller = new AbortController();
  let timer: ReturnType<typeof setTimeout> | undefined;
  // Covers the whole answer: one that stops halfway is as lost as one that never starts.
  const tooLate = new Promise<never>((_, reject) => {
    timer = setTimeout(() => {
      reject(
        new ApiError(
          "GAIA did not answer in time. Check your connection and try again.",
          0,
        ),
      );
      controller.abort();
    }, timeoutMs);
  });
  try {
    return await Promise.race([
      exchange<T>(path, options, controller.signal),
      tooLate,
    ]);
  } finally {
    clearTimeout(timer);
  }
}

async function exchange<T>(
  path: string,
  options: ApiRequestOptions,
  signal: AbortSignal | undefined,
): Promise<T> {
  const { method = "GET", body, credentials } = options;
  const origin = options.origin ?? getApiOrigin();
  const headers = buildAuthHeaders(credentials);
  if (body !== undefined) headers["Content-Type"] = "application/json";

  let response: Response;
  try {
    response = await fetch(apiUrl(path, origin), {
      method,
      headers,
      body: requestBody(options),
      signal,
    });
  } catch (error) {
    if ((error as { name?: string })?.name === "AbortError") throw error;
    throw new ApiError(
      "Could not reach GAIA. Check your connection and try again.",
      0,
    );
  }

  if (!response.ok) {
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
