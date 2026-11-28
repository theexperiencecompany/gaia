"use client";

import type { Component } from "@effect/ui";
import {
  UseCaseDetailPage,
  type UseCaseDetailProps,
} from "@heygaia/effect-ui/pages/marketing/UseCaseDetailPage";
import { useMemo } from "react";
import { EffectRoot } from "@/components/effect/EffectRoot";

/**
 * Client adapter: the page component is a function, so it must be imported
 * inside the client bundle rather than passed from a Server Component. The
 * route resolves the explore or community workflow, its derived header facts
 * and its breadcrumbs, so both branches render one snapshot; only "You might
 * also like" fetches, from the same explore endpoint the React section reads.
 */
export function EffectMarketingUseCaseDetailPage({
  apiBaseUrl,
  content,
}: {
  apiBaseUrl: string;
  content: UseCaseDetailProps;
}) {
  const props = useMemo<Component.Props<typeof UseCaseDetailPage>>(
    () => content,
    [content],
  );

  return (
    <EffectRoot
      component={UseCaseDetailPage}
      props={props}
      apiBaseUrl={apiBaseUrl}
    />
  );
}
