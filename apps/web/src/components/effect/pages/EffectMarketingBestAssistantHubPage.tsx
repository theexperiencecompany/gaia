"use client";

import type { Component } from "@effect/ui";
import {
  BestAssistantHubPage,
  type BestAssistantHubProps,
} from "@heygaia/effect-ui/pages/marketing/BestAssistantHubPage";
import { useMemo } from "react";
import { EffectRoot } from "@/components/effect/EffectRoot";

/**
 * Client adapter for the four `/best-ai-*` buyer's guides. The route derives
 * every section from its own `BestHubConfig`, the ranked comparison data and
 * `MARKETING_PAGES`, so both branches read one snapshot.
 */
export function EffectMarketingBestAssistantHubPage({
  apiBaseUrl,
  content,
}: {
  apiBaseUrl: string;
  content: BestAssistantHubProps;
}) {
  const props = useMemo<Component.Props<typeof BestAssistantHubPage>>(
    () => content,
    [content],
  );

  return (
    <EffectRoot
      component={BestAssistantHubPage}
      props={props}
      apiBaseUrl={apiBaseUrl}
    />
  );
}
