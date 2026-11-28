"use client";

import type { Component } from "@effect/ui";
import {
  MarketplaceDirectoryPage,
  type MarketplaceDirectoryPageProps,
} from "@heygaia/effect-ui/pages/marketing/MarketplaceDirectoryPage";
import { useMemo } from "react";
import { EffectRoot } from "@/components/effect/EffectRoot";

/**
 * Client adapter for `/marketplace/page/[page]`. The route slices the same
 * directory page the React branch renders and hands it over; the page draws the
 * H1, the A-to-Z section and the directory pager.
 */
export function EffectMarketingMarketplaceDirectoryPage({
  apiBaseUrl,
  content,
}: {
  apiBaseUrl: string;
  content: MarketplaceDirectoryPageProps;
}) {
  const props = useMemo<Component.Props<typeof MarketplaceDirectoryPage>>(
    () => content,
    [content],
  );

  return (
    <EffectRoot
      component={MarketplaceDirectoryPage}
      props={props}
      apiBaseUrl={apiBaseUrl}
    />
  );
}
