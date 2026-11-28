"use client";

import type { Component } from "@effect/ui";
import {
  ComparePage,
  type ComparePageProps,
} from "@heygaia/effect-ui/pages/marketing/ComparePage";
import { useMemo } from "react";
import { EffectRoot } from "@/components/effect/EffectRoot";

/**
 * Client adapter: the page component is a function, so it must be imported
 * inside the client bundle rather than passed from a Server Component. The
 * route groups the translated comparisons with the same category map and
 * pagination helpers `ComparisonsHub` uses, so both branches render one
 * snapshot.
 */
export function EffectMarketingComparePage({
  apiBaseUrl,
  content,
}: {
  apiBaseUrl: string;
  content: ComparePageProps;
}) {
  const props = useMemo<Component.Props<typeof ComparePage>>(
    () => content,
    [content],
  );

  return (
    <EffectRoot component={ComparePage} props={props} apiBaseUrl={apiBaseUrl} />
  );
}
