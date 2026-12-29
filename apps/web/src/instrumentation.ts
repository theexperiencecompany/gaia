import { warnWhenInternalApiTokenMissing } from "@/lib/internalApiHeaders";

export function register() {
  // Sentry auto-instrumentation is intentionally disabled — see apps/web/CLAUDE.md before re-enabling.
  warnWhenInternalApiTokenMissing();
}

export const onRequestError: (
  ...args: Parameters<typeof import("@sentry/nextjs").captureRequestError>
) => ReturnType<typeof import("@sentry/nextjs").captureRequestError> = async (
  ...args
) => {
  // Sentry server reporting is production-only; skipping in dev avoids
  // compiling @sentry/core + @sentry/server-utils (~3.2 MB) into dev chunks.
  if (process.env.NODE_ENV !== "production") return;
  const { captureRequestError } = await import("@sentry/nextjs");
  return captureRequestError(...args);
};
