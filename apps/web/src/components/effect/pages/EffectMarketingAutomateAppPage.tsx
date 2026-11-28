"use client";

import type { Component } from "@effect/ui";
import {
  AutomateAppPage,
  type AutomateAppProps,
} from "@heygaia/effect-ui/pages/marketing/AutomateDetailPage";
import { useMemo } from "react";
import { EffectRoot } from "@/components/effect/EffectRoot";

/**
 * Client adapter: the page component is a function, so it must be imported
 * inside the client bundle rather than passed from a Server Component.
 *
 * `/automate/with/[app]`: the route resolves the app, every combo of it and the localized breadcrumbs, so both branches render one grid.
 */
export function EffectMarketingAutomateAppPage({
  apiBaseUrl,
  content,
}: {
  apiBaseUrl: string;
  content: AutomateAppProps;
}) {
  const props = useMemo<Component.Props<typeof AutomateAppPage>>(
    () => content,
    [content],
  );

  return (
    <EffectRoot
      component={AutomateAppPage}
      props={props}
      apiBaseUrl={apiBaseUrl}
    />
  );
}
