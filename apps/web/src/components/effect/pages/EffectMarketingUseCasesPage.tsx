"use client";

import type { Component } from "@effect/ui";
import {
  UseCasesPage,
  type UseCasesPageProps,
} from "@heygaia/effect-ui/pages/marketing/UseCasesPage";
import { useMemo } from "react";
import { EffectRoot } from "@/components/effect/EffectRoot";

/**
 * Client adapter: the page component is a function, so it must be imported
 * inside the client bundle rather than passed from a Server Component. Explore
 * and community cards come from the same endpoints the React section reads;
 * the category chips and their filter are the page's own state.
 */
export function EffectMarketingUseCasesPage({
  apiBaseUrl,
  content,
}: {
  apiBaseUrl: string;
  content: UseCasesPageProps;
}) {
  const props = useMemo<Component.Props<typeof UseCasesPage>>(
    () => content,
    [content],
  );

  return (
    <EffectRoot
      component={UseCasesPage}
      props={props}
      apiBaseUrl={apiBaseUrl}
    />
  );
}
