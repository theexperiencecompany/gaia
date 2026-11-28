"use client";

import type { Component } from "@effect/ui";
import {
  LearnCategoryPage,
  type LearnCategoryProps,
} from "@heygaia/effect-ui/pages/marketing/LearnPage";
import { useMemo } from "react";
import { EffectRoot } from "@/components/effect/EffectRoot";

/**
 * Client adapter: the page component is a function, so it must be imported
 * inside the client bundle rather than passed from a Server Component.
 *
 * `/learn/category/[category]`: the route resolves one glossary category, its label and the localized breadcrumbs, so both branches render the same grid.
 */
export function EffectMarketingLearnCategoryPage({
  apiBaseUrl,
  content,
}: {
  apiBaseUrl: string;
  content: LearnCategoryProps;
}) {
  const props = useMemo<Component.Props<typeof LearnCategoryPage>>(
    () => content,
    [content],
  );

  return (
    <EffectRoot
      component={LearnCategoryPage}
      props={props}
      apiBaseUrl={apiBaseUrl}
    />
  );
}
