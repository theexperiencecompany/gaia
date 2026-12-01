import { ApiError } from "@shared/api";
import type { SecretRequestPreview } from "@shared/api/generated";
import { useCallback, useEffect, useState } from "react";

import { reportToSentry } from "@/lib/observability/reportToSentry";

import { vaultApi } from "../api/vaultApi";

const HTTP_UNAUTHORIZED = 401;
const HTTP_NOT_FOUND = 404;

/** Where a request is read from: a chat card holds its id, a short link its code. */
export type SecretRequestSource = { requestId: string } | { code: string };

export type SecretRequestPhase =
  | { kind: "loading" }
  | { kind: "ready"; preview: SecretRequestPreview }
  | { kind: "saved"; preview: SecretRequestPreview }
  | { kind: "expired" }
  | { kind: "signin" }
  | { kind: "unavailable" };

export interface SecretRequestState {
  phase: SecretRequestPhase;
  isSaving: boolean;
  /** The server's refusal of the last save, shown under the fields for a retry. */
  error: string | null;
  submit: (values: Record<string, string>) => void;
}

function load(byCode: boolean, id: string): Promise<SecretRequestPreview> {
  return byCode ? vaultApi.openLink(id) : vaultApi.getRequest(id);
}

function failedPhase(error: unknown): SecretRequestPhase {
  if (error instanceof ApiError && error.status === HTTP_UNAUTHORIZED) {
    return { kind: "signin" };
  }
  if (error instanceof ApiError && error.status === HTTP_NOT_FOUND) {
    return { kind: "expired" };
  }
  reportToSentry(error);
  return { kind: "unavailable" };
}

/**
 * Load a secret request and save what the user types into it. The values go
 * straight to the API from the form, and are never kept anywhere else.
 */
export function useSecretRequest(
  source: SecretRequestSource,
): SecretRequestState {
  const [phase, setPhase] = useState<SecretRequestPhase>({ kind: "loading" });
  const [isSaving, setIsSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const byCode = "code" in source;
  const id = "code" in source ? source.code : source.requestId;

  useEffect(() => {
    let cancelled = false;
    load(byCode, id).then(
      (preview) => {
        if (!cancelled) setPhase({ kind: "ready", preview });
      },
      (failure: unknown) => {
        if (!cancelled) setPhase(failedPhase(failure));
      },
    );
    return () => {
      cancelled = true;
    };
  }, [byCode, id]);

  const submit = useCallback(
    (values: Record<string, string>) => {
      if (phase.kind !== "ready") return;
      const { preview } = phase;
      setIsSaving(true);
      setError(null);
      vaultApi
        .submitRequest(preview.request_id, values)
        .then(
          (saved) => {
            if (saved.status === "saved") {
              setPhase({ kind: "saved", preview });
            } else {
              setError(saved.error ?? "That didn't save. Try again.");
            }
          },
          (failure: unknown) => setPhase(failedPhase(failure)),
        )
        .finally(() => setIsSaving(false));
    },
    [phase],
  );

  return { phase, isSaving, error, submit };
}
