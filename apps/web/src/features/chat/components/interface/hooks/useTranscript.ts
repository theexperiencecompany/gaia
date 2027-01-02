import { type ComponentType, useEffect, useState } from "react";
import type { ChatTranscriptProps } from "@/features/chat/components/interface/layouts/ChatTranscript";

type Transcript = ComponentType<ChatTranscriptProps>;

let loaded: Transcript | null = null;

/** Load the transcript (markdown, every tool card: ~250 KB gzip) beside the page, so a new chat never waits for it. */
export async function loadTranscript(): Promise<Transcript> {
  const module = await import(
    "@/features/chat/components/interface/layouts/ChatTranscript"
  );
  loaded = module.ChatTranscript;
  return loaded;
}

/**
 * The transcript once it is both needed and loaded; null before.
 *
 * Not React.lazy: its Suspense fallback is another tree, which would rebuild the message box.
 */
export function useTranscript(isNeeded: boolean): Transcript | null {
  const [transcript, setTranscript] = useState<Transcript | null>(() => loaded);
  const [failure, setFailure] = useState<unknown>(null);
  const isMissing = isNeeded && transcript === null;
  useEffect(() => {
    if (!isMissing) return;
    loadTranscript()
      .then((component) => setTranscript(() => component))
      .catch(setFailure);
  }, [isMissing]);
  // To the error boundary, where React.lazy's own failure would go.
  if (failure) throw failure;
  return isNeeded ? transcript : null;
}
