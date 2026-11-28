"use client";

import type { Component } from "@effect/ui";
import {
  AutomatePage,
  type AutomateProps,
} from "@heygaia/effect-ui/pages/marketing/AutomatePage";
import { useMemo } from "react";
import { EffectRoot } from "@/components/effect/EffectRoot";

/**
 * Client adapter: the page component is a function, so it must be imported
 * inside the client bundle rather than passed from a Server Component.
 *
 * `/automate` and `/automate/page/[page]`: the route pages the combos in the hub's letter order and hands over the letter jump nav, the current page's groups and the CTA copy.
 */
export function EffectMarketingAutomatePage({
  apiBaseUrl,
  content,
}: {
  apiBaseUrl: string;
  content: AutomateProps;
}) {
  const props = useMemo<Component.Props<typeof AutomatePage>>(
    () => content,
    [content],
  );

  return (
    <EffectRoot
      component={AutomatePage}
      props={props}
      apiBaseUrl={apiBaseUrl}
    />
  );
}
