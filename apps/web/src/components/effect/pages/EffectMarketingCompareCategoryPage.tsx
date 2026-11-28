"use client";

import type { Component } from "@effect/ui";
import {
  CompareCategoryPage,
  type CompareCategoryProps,
} from "@heygaia/effect-ui/pages/marketing/CompareCategoryPage";
import { useMemo } from "react";
import { EffectRoot } from "@/components/effect/EffectRoot";

/**
 * Client adapter for `/compare/category/[category]`. The route resolves the
 * translated title, subtitle, breadcrumbs and card titles, and both branches
 * render the same snapshot.
 */
export function EffectMarketingCompareCategoryPage({
  apiBaseUrl,
  content,
}: {
  apiBaseUrl: string;
  content: CompareCategoryProps;
}) {
  const props = useMemo<Component.Props<typeof CompareCategoryPage>>(
    () => content,
    [content],
  );

  return (
    <EffectRoot
      component={CompareCategoryPage}
      props={props}
      apiBaseUrl={apiBaseUrl}
    />
  );
}
