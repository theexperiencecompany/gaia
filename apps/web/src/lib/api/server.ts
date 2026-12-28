import { ApiError, REQUEST_ID_HEADER } from "@shared/api";
import type { paths } from "@shared/api/generated";
import { PHASE_PRODUCTION_BUILD } from "next/constants";
import createClient from "openapi-fetch";
import pRetry from "p-retry";
import { cache } from "react";
import { internalApiHeaders } from "@/lib/internalApiHeaders";
import { getServerApiBaseUrl } from "@/lib/serverApiBaseUrl";
import {
  BUILD_RATE_LIMIT_WAITS,
  MAX_RATE_LIMIT_WAIT_SECONDS,
} from "../../../build-rate-limit.mjs";
import { toApiOrigin } from "./origin";

/**
 * A build waits out a briefly slow API, a gateway with no API behind it (a
 * deploy's rolling restart) and a rate limit window (a build without
 * INTERNAL_API_TOKEN, as on a fork PR, shares one address's anonymous ceiling)
 * and still fails on an outage; a visitor's render fails fast.
 */
const BUILD_FETCH_POLICY = {
  timeoutMs: 30_000,
  retries: 3,
  rateLimitWaits: BUILD_RATE_LIMIT_WAITS,
} as const;
const REQUEST_FETCH_POLICY = {
  timeoutMs: 10_000,
  retries: 0,
  rateLimitWaits: 0,
} as const;

const TOO_MANY_REQUESTS = 429;
/** Statuses the proxy in front of the API answers with when the API did not. */
const GATEWAY_STATUSES: ReadonlySet<number> = new Set([502, 503, 504]);

/** A gateway answer an attempt gives up on so the next one can reach the API. */
class GatewayError extends Error {
  constructor(status: number) {
    super(`The API gateway answered ${status}`);
    this.name = "GatewayError";
  }
}

function isProductionBuild(): boolean {
  return process.env.NEXT_PHASE === PHASE_PRODUCTION_BUILD;
}

/**
 * Let go of a response nobody will read. Never awaited: Next.js's fetch keeps a copy of the body, and
 * a stream split in two finishes cancelling only when both halves do, so waiting would hang the build.
 */
function discardBody(response: Response): void {
  void response.body?.cancel();
}

/** Seconds a 429 asks the caller to wait, or null when it names no wait a build can sit out. */
function rateLimitWaitSeconds(response: Response): number | null {
  const retryAfter = response.headers.get("Retry-After");
  if (response.status !== TOO_MANY_REQUESTS || retryAfter === null) return null;
  const seconds = Number(retryAfter);
  return Number.isInteger(seconds) &&
    seconds >= 0 &&
    seconds <= MAX_RATE_LIMIT_WAIT_SECONDS
    ? seconds
    : null;
}

/**
 * Fetch the API with the phase's per-attempt timeout and the server's token,
 * retrying timeouts, network errors and gateway answers (the last attempt's is
 * handed back), and at build time waiting out a 429's Retry-After a bounded
 * number of times before handing the 429 back.
 */
export async function serverFetch(request: Request): Promise<Response> {
  const { timeoutMs, retries, rateLimitWaits } = isProductionBuild()
    ? BUILD_FETCH_POLICY
    : REQUEST_FETCH_POLICY;
  for (let waited = 0; ; waited++) {
    const response = await pRetry(
      async (attemptNumber) => {
        const attempt = request.clone();
        for (const [name, value] of Object.entries(internalApiHeaders())) {
          attempt.headers.set(name, value);
        }
        const answer = await fetch(attempt, {
          signal: AbortSignal.timeout(timeoutMs),
          // Next.js answers a repeated GET within a render from memory, so a retry would
          // get the first failure back; a keepalive request is the one kind it always sends.
          keepalive: retries > 0,
        });
        if (!GATEWAY_STATUSES.has(answer.status) || attemptNumber > retries) {
          return answer;
        }
        discardBody(answer);
        throw new GatewayError(answer.status);
      },
      { retries },
    );
    const waitSeconds = rateLimitWaitSeconds(response);
    if (waitSeconds === null || waited >= rateLimitWaits) return response;
    discardBody(response);
    await new Promise((resolve) => setTimeout(resolve, waitSeconds * 1000));
  }
}

/**
 * Share a server read across every page one build process prerenders, keyed by its arguments.
 *
 * A running server keeps one read per request (React cache), so ISR still sees fresh data.
 * A failed read is dropped, so the next page that asks reads again instead of reusing the failure.
 */
export function sharedAcrossBuild<Args extends readonly unknown[], T>(
  read: (...args: Args) => Promise<T>,
): (...args: Args) => Promise<T> {
  const perRequest = cache(read);
  const buildReads = new Map<string, Promise<T>>();
  return (...args) => {
    if (!isProductionBuild()) return perRequest(...args);
    const key = JSON.stringify(args);
    const shared = buildReads.get(key);
    if (shared) return shared;
    const pending = read(...args);
    buildReads.set(key, pending);
    pending.catch(() => {
      if (buildReads.get(key) === pending) buildReads.delete(key);
    });
    return pending;
  };
}

/**
 * Keep a read's answer in this server process for ttlMs, for data only a release changes.
 *
 * It holds the answer, never the pending read: a Worker may not wait on another request's I/O.
 * A failed read is not kept.
 */
export function rememberedFor<T>(
  ttlMs: number,
  read: () => Promise<T>,
): () => Promise<T> {
  let kept: { readonly value: T; readonly until: number } | null = null;
  return async () => {
    if (kept !== null && Date.now() < kept.until) return kept.value;
    const value = await read();
    kept = { value, until: Date.now() + ttlMs };
    return value;
  };
}

/**
 * The typed client for server components and route handlers.
 *
 * Same generated `paths` as the browser client, but over the server-only base
 * (`API_BASE_URL_INTERNAL`) and plain fetch: no cookies, no interceptors, no
 * toasts. Returns null when no base is configured, like getServerApiBaseUrl.
 */
export function serverApi() {
  const base = getServerApiBaseUrl();
  if (!base) return null;
  return createClient<paths>({
    baseUrl: toApiOrigin(base),
    fetch: serverFetch,
  });
}

/** Turn a failed openapi-fetch result into the shared ApiError. */
export function serverApiError(response: Response, body: unknown): ApiError {
  return ApiError.fromBody(response.status, body, {
    requestId: response.headers.get(REQUEST_ID_HEADER) ?? undefined,
  });
}

interface ServerResult<T> {
  readonly data?: T;
  readonly error?: unknown;
  readonly response: Response;
}

/** The data of a server read, or the read's failure thrown as an ApiError. */
export function serverData<T>(result: ServerResult<T>): T {
  if (result.error !== undefined || result.data === undefined) {
    throw serverApiError(result.response, result.error);
  }
  return result.data;
}

/** Like serverData, but a 404 is an answer (null) rather than a failure. */
export function serverDataOrNull<T>(result: ServerResult<T>): T | null {
  if (result.response.status === 404) return null;
  return serverData(result);
}
