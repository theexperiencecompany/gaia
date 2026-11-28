"use client";

import type { Component } from "@effect/ui";
import { LiveViewPage } from "@heygaia/effect-ui/pages/live/LiveViewPage";
import { useMemo } from "react";
import { EffectRoot } from "@/components/effect/EffectRoot";

/**
 * Client adapter for `/live/[code]`. The route computes the socket URL and the
 * decision endpoint from the link's code and token, the same two values the
 * React page derives, so neither branch builds a different address.
 */
export function EffectLiveViewPage({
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
  const props = useMemo<Component.Props<typeof LiveViewPage>>(
    () => ({ socketUrl, decisionUrl, hasToken }),
    [socketUrl, decisionUrl, hasToken],
  );

  return (
    <EffectRoot
      component={LiveViewPage}
      props={props}
      apiBaseUrl={apiBaseUrl}
    />
  );
}
