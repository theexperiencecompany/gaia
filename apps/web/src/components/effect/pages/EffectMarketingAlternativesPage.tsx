"use client";

import type { Component } from "@effect/ui";
import {
  AlternativesPage,
  type AlternativesPageProps,
} from "@heygaia/effect-ui/pages/marketing/AlternativesPage";
import { useMemo } from "react";
import { EffectRoot } from "@/components/effect/EffectRoot";

/**
 * Client adapter: the page component is a function, so it must be imported
 * inside the client bundle rather than passed from a Server Component. The
 * route groups the translated alternatives into the hub's sections, so both
 * branches render one snapshot.
 */
export function EffectMarketingAlternativesPage({
  apiBaseUrl,
  content,
}: {
  apiBaseUrl: string;
  content: AlternativesPageProps;
}) {
  const props = useMemo<Component.Props<typeof AlternativesPage>>(
    () => content,
    [content],
  );

  return (
    <EffectRoot
      component={AlternativesPage}
      props={props}
      apiBaseUrl={apiBaseUrl}
    />
  );
}
