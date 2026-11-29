"use client";

import type { Component } from "@effect/ui";
import {
  FeatureDetailPage,
  type FeatureDetailProps,
} from "@heygaia/effect-ui/pages/marketing/FeatureDetailPage";
import { useMemo } from "react";
import { EffectRoot } from "@/components/effect/EffectRoot";

/**
 * Client adapter: the page component is a function, so it must be imported
 * inside the client bundle rather than passed from a Server Component. The
 * route builds the same feature snapshot the React branch receives, so both
 * trees render one source of truth.
 */
export function EffectMarketingFeatureDetailPage({
  apiBaseUrl,
  content,
}: {
  apiBaseUrl: string;
  content: FeatureDetailProps;
}) {
  const props = useMemo<Component.Props<typeof FeatureDetailPage>>(
    () => content,
    [content],
  );

  return (
    <EffectRoot
      component={FeatureDetailPage}
      props={props}
      apiBaseUrl={apiBaseUrl}
    />
  );
}
