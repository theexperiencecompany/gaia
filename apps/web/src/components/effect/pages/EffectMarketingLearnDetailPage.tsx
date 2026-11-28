"use client";

import type { Component } from "@effect/ui";
import {
  LearnDetailPage,
  type LearnDetailProps,
} from "@heygaia/effect-ui/pages/marketing/LearnDetailPage";
import { useMemo } from "react";
import { EffectRoot } from "@/components/effect/EffectRoot";

/**
 * Client adapter: the page component is a function, so it must be imported
 * inside the client bundle rather than passed from a Server Component.
 *
 * `/learn/[term]`: the route resolves the translated term, its related terms, automations, comparisons and docs guides, so both branches render one snapshot.
 */
export function EffectMarketingLearnDetailPage({
  apiBaseUrl,
  content,
}: {
  apiBaseUrl: string;
  content: LearnDetailProps;
}) {
  const props = useMemo<Component.Props<typeof LearnDetailPage>>(
    () => content,
    [content],
  );

  return (
    <EffectRoot
      component={LearnDetailPage}
      props={props}
      apiBaseUrl={apiBaseUrl}
    />
  );
}
