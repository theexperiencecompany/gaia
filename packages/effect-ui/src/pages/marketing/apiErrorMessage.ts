import type { ApiError } from "../../services/Api";

/**
 * The error envelope's `message`, as React's `apiErrorMessage` reads it
 * (`app/schemas/errors.py` puts the server's words at the top level, never
 * under `detail`). A transport error carries no envelope, so the caller's own
 * copy stands in.
 */
export const envelopeMessage = (error: ApiError, fallback: string): string => {
  try {
    const parsed = JSON.parse(error.message) as { message?: unknown };
    if (typeof parsed.message === "string" && parsed.message !== "") {
      return parsed.message;
    }
  } catch {
    // A transport error has no envelope; fall through to the page's copy.
  }
  return fallback;
};
