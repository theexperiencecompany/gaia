"use client";

import { EffectLiveViewPage } from "./pages/EffectLiveViewPage";

/**
 * `/live/[code]`'s `?effect=1` branch. The route computes the socket URL and
 * the decision endpoint from the link's code and token and hands them over;
 * the layout's Toaster and metadata stay React.
 */
export function EffectLiveBranch({
  apiBaseUrl,
  socketUrl,
  decisionUrl,
  hasToken,
}: {
  apiBaseUrl: string;
  socketUrl: string;
  decisionUrl: string;
  hasToken: boolean;
}) {
  return (
    <EffectLiveViewPage
      apiBaseUrl={apiBaseUrl}
      socketUrl={socketUrl}
      decisionUrl={decisionUrl}
      hasToken={hasToken}
    />
  );
}
