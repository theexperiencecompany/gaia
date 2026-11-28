"use client";

import type { Component } from "@effect/ui";
import {
  FeaturesPage,
  type FeaturesProps,
} from "@heygaia/effect-ui/pages/marketing/FeaturesPage";
import { useMemo } from "react";
import { EffectRoot } from "@/components/effect/EffectRoot";

/**
 * Client adapter: the page component is a function, so it must be imported
 * inside the client bundle rather than passed from a Server Component. The
 * route derives `content` from the same catalogue modules `FeaturesGrid`
 * reads, so both branches render identical copy and links.
 */
export function EffectMarketingFeaturesPage({
  apiBaseUrl,
  content,
}: {
  apiBaseUrl: string;
  content: FeaturesProps;
}) {
  const props = useMemo<Component.Props<typeof FeaturesPage>>(
    () => content,
    [content],
  );

  return (
    <EffectRoot
      component={FeaturesPage}
      props={props}
      apiBaseUrl={apiBaseUrl}
    />
  );
}
