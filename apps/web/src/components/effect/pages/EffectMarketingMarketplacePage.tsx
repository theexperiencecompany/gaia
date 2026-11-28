"use client";

import type { Component } from "@effect/ui";
import {
  MarketplacePage,
  type MarketplaceProps,
} from "@heygaia/effect-ui/pages/marketing/MarketplacePage";
import { useMemo } from "react";
import { EffectRoot } from "@/components/effect/EffectRoot";

/**
 * Client adapter for `/marketplace`. The route server-renders the header's
 * data (the native catalogue and the A-to-Z directory) and hands the same
 * objects to this page; the card grid loads the community page through the
 * page's `Query.Service`, exactly as the React branch's client component
 * does.
 */
export function EffectMarketingMarketplacePage({
  apiBaseUrl,
  native,
  directory,
  directoryTotalPages,
  initialSearch,
  initialCategory,
}: {
  apiBaseUrl: string;
  native: MarketplaceProps["native"];
  directory: MarketplaceProps["directory"];
  directoryTotalPages: number;
  initialSearch: string;
  initialCategory: string;
}) {
  const props = useMemo<Component.Props<typeof MarketplacePage>>(
    () => ({
      native,
      directory,
      directoryTotalPages,
      initialSearch,
      initialCategory,
    }),
    [native, directory, directoryTotalPages, initialSearch, initialCategory],
  );

  return (
    <EffectRoot
      component={MarketplacePage}
      props={props}
      apiBaseUrl={apiBaseUrl}
    />
  );
}
