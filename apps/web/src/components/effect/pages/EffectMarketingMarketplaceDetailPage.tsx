"use client";

import type { Component } from "@effect/ui";
import {
  MarketplaceDetailPage,
  type MarketplaceDetailProps,
} from "@heygaia/effect-ui/pages/marketing/MarketplaceDetailPage";
import { useMemo } from "react";
import { EffectRoot } from "@/components/effect/EffectRoot";

/**
 * Client adapter for `/marketplace/[slug]`. The route server-loads the
 * integration and its related lists, exactly as the React detail page does, so
 * the page renders from props with no query.
 */
export function EffectMarketingMarketplaceDetailPage({
  apiBaseUrl,
  content,
}: {
  apiBaseUrl: string;
  content: MarketplaceDetailProps;
}) {
  const props = useMemo<Component.Props<typeof MarketplaceDetailPage>>(
    () => content,
    [content],
  );

  return (
    <EffectRoot
      component={MarketplaceDetailPage}
      props={props}
      apiBaseUrl={apiBaseUrl}
    />
  );
}
