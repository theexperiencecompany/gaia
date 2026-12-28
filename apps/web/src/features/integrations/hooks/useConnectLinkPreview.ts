import type { ConnectLinkPreviewResponse } from "@shared/api/generated";
import { useEffect, useState } from "react";

import { reportToSentry } from "@/lib/observability/reportToSentry";

import { previewConnectLink } from "../api/connectLinkApi";

export type ConnectLinkPreviewState =
  | { kind: "loading" }
  | { kind: "ready"; preview: ConnectLinkPreviewResponse }
  | { kind: "expired" }
  | { kind: "unavailable" };

/**
 * Preview a connect link's code. A failed preview is reported and leaves the
 * code itself good, so the page can ask for the preview again.
 */
export function useConnectLinkPreview(code: string): {
  state: ConnectLinkPreviewState;
  retry: () => void;
} {
  const [attempt, setAttempt] = useState(0);
  const [state, setState] = useState<ConnectLinkPreviewState>({
    kind: "loading",
  });

  useEffect(() => {
    let cancelled = false;
    previewConnectLink(code).then(
      (preview) => {
        if (cancelled) return;
        setState(preview ? { kind: "ready", preview } : { kind: "expired" });
      },
      (error: unknown) => {
        reportToSentry(error);
        if (!cancelled) setState({ kind: "unavailable" });
      },
    );
    return () => {
      cancelled = true;
    };
  }, [code, attempt]);

  const retry = () => {
    setState({ kind: "loading" });
    setAttempt((n) => n + 1);
  };
  return { state, retry };
}
