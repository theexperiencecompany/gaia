import { Api, ApiError, type ApiShape } from "@heygaia/effect-ui/services/Api";
import { Effect, Layer, Schema } from "effect";

const FETCH_TIMEOUT_MS = 5_000;

const toApiError = (cause: unknown): ApiError =>
  cause instanceof ApiError
    ? cause
    : new ApiError({ status: 0, message: String(cause) });

/**
 * `Api` for a server render. `ApiLive` is browser-only: it relies on the
 * browser's cookie jar and on `credentials: "include"`. A server render has
 * neither, so the request carries the caller's `Cookie` header itself.
 */
export const ApiServerLive = (baseUrl: string, cookieHeader: string) =>
  Layer.succeed(
    Api,
    Api.of({
      request: ((path, init, schema) =>
        Effect.gen(function* () {
          const response = yield* Effect.tryPromise({
            try: () =>
              fetch(`${baseUrl.replace(/\/$/, "")}${path}`, {
                ...init,
                cache: "no-store",
                headers: {
                  "content-type": "application/json",
                  ...(cookieHeader === "" ? {} : { cookie: cookieHeader }),
                  ...(init.headers ?? {}),
                },
                signal: AbortSignal.timeout(FETCH_TIMEOUT_MS),
              }),
            catch: toApiError,
          });

          if (!response.ok) {
            const body = yield* Effect.tryPromise({
              try: () => response.text(),
              catch: toApiError,
            }).pipe(Effect.orElseSucceed(() => ""));
            return yield* Effect.fail(
              new ApiError({
                status: response.status,
                message: body || response.statusText,
              }),
            );
          }

          const json = yield* Effect.tryPromise({
            try: () => response.json() as Promise<unknown>,
            catch: toApiError,
          });

          return yield* Schema.decodeUnknownEffect(schema)(json).pipe(
            Effect.mapError(toApiError),
          );
        })) satisfies ApiShape["request"],
    }),
  );
