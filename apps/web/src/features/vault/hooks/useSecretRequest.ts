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
  submit: (values: Record<string, string>, addHosts: boolean) => void;
}

/** Where a tab keeps the request a spent link opened, so a reload reads it by id. */
const OPENED_LINK_KEY = "vault-secret-link:";
/** One open per code: a link is spent on first open, so a second concurrent open would 404. */
const openingLinks = new Map<string, Promise<SecretRequestPreview>>();

function openLinkOnce(code: string): Promise<SecretRequestPreview> {
  const opened = sessionStorage.getItem(OPENED_LINK_KEY + code);
  if (opened) return vaultApi.getRequest(opened);
  const inFlight = openingLinks.get(code);
  if (inFlight) return inFlight;
  const opening = vaultApi.openLink(code).then((preview) => {
    sessionStorage.setItem(OPENED_LINK_KEY + code, preview.request_id);
    return preview;
  });
  openingLinks.set(code, opening);
  // Forgotten either way; the caller's own chain handles a failure.
  const forget = () => openingLinks.delete(code);
  opening.then(forget, forget);
  return opening;
}

function load(byCode: boolean, id: string): Promise<SecretRequestPreview> {
  return byCode ? openLinkOnce(id) : vaultApi.getRequest(id);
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
    (values: Record<string, string>, addHosts: boolean) => {
      if (phase.kind !== "ready") return;
      const { preview } = phase;
      setIsSaving(true);
      setError(null);
      vaultApi
        .submitRequest(preview.request_id, values, addHosts)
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
