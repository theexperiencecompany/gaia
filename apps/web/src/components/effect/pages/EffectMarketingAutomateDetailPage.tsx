"use client";

import type { Component } from "@effect/ui";
import {
  AutomateDetailPage,
  type AutomateDetailProps,
} from "@heygaia/effect-ui/pages/marketing/AutomateDetailPage";
import { useMemo } from "react";
import { EffectRoot } from "@/components/effect/EffectRoot";

/**
 * Client adapter: the page component is a function, so it must be imported
 * inside the client bundle rather than passed from a Server Component.
 *
 * `/automate/[combo]`: the route resolves the translated combo, its marketplace/compare hrefs and its docs guides, so both branches render one snapshot.
 */
export function EffectMarketingAutomateDetailPage({
  apiBaseUrl,
  content,
}: {
  apiBaseUrl: string;
  content: AutomateDetailProps;
}) {
  const props = useMemo<Component.Props<typeof AutomateDetailPage>>(
    () => content,
    [content],
  );

  return (
    <EffectRoot
      component={AutomateDetailPage}
      props={props}
      apiBaseUrl={apiBaseUrl}
    />
  );
}
