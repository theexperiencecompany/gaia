"use client";

import type { Component } from "@effect/ui";
import {
  LearnPage,
  type LearnProps,
} from "@heygaia/effect-ui/pages/marketing/LearnPage";
import { useMemo } from "react";
import { EffectRoot } from "@/components/effect/EffectRoot";

/**
 * Client adapter: the page component is a function, so it must be imported
 * inside the client bundle rather than passed from a Server Component.
 *
 * `/learn` and `/learn/page/[page]`: the route pages the glossary in the hub's category order and hands over the translated headings, category labels and the current page's terms, so both branches render one snapshot.
 */
export function EffectMarketingLearnPage({
  apiBaseUrl,
  content,
}: {
  apiBaseUrl: string;
  content: LearnProps;
}) {
  const props = useMemo<Component.Props<typeof LearnPage>>(
    () => content,
    [content],
  );

  return (
    <EffectRoot component={LearnPage} props={props} apiBaseUrl={apiBaseUrl} />
  );
}
