"use client";

import type { Component } from "@effect/ui";
import {
  CompareDetailPage,
  type CompareDetailProps,
} from "@heygaia/effect-ui/pages/marketing/CompareDetailPage";
import { useMemo } from "react";
import { EffectRoot } from "@/components/effect/EffectRoot";

/**
 * Client adapter: the page component is a function, so it must be imported
 * inside the client bundle rather than passed from a Server Component. The
 * route resolves the comparison, its translations, the related links and the
 * marketplace CTA, so both branches render one snapshot.
 */
export function EffectMarketingCompareDetailPage({
  apiBaseUrl,
  content,
}: {
  apiBaseUrl: string;
  content: CompareDetailProps;
}) {
  const props = useMemo<Component.Props<typeof CompareDetailPage>>(
    () => content,
    [content],
  );

  return (
    <EffectRoot
      component={CompareDetailPage}
      props={props}
      apiBaseUrl={apiBaseUrl}
    />
  );
}
