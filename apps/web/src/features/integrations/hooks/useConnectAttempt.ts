"use client";

import { useCallback, useState } from "react";

const CONNECT_FAILED_MESSAGE = "Connection failed";

/** A connect attempt's failure copy: the thrown error's own words, else the shared one. */
export function connectErrorMessage(error: unknown): string {
  return error instanceof Error && error.message
    ? error.message
    : CONNECT_FAILED_MESSAGE;
}

/** The copy for an attempt that answered without connecting: the API's message, else its status. */
export function connectOutcomeMessage(outcome: {
  status: string;
  message?: string | null;
}): string {
  return outcome.message || `${CONNECT_FAILED_MESSAGE}: ${outcome.status}`;
}

/** The one owner of a connect attempt's pending flag and error message. */
export function useConnectAttempt() {
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const start = useCallback(() => {
    setPending(true);
    setError(null);
  }, []);

  const settle = useCallback(() => {
    setPending(false);
    setError(null);
  }, []);

  /** Ends the attempt with a thrown error, or with an outcome message already worded. */
  const fail = useCallback((reason: unknown) => {
    setPending(false);
    setError(typeof reason === "string" ? reason : connectErrorMessage(reason));
  }, []);

  const clearError = useCallback(() => setError(null), []);

  return { pending, error, start, settle, fail, clearError };
}
