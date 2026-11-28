"use client";

import type { Component } from "@effect/ui";
import {
  AlternativeDetailPage,
  type AlternativeDetailProps,
} from "@heygaia/effect-ui/pages/marketing/AlternativeDetailPage";
import { useMemo } from "react";
import { EffectRoot } from "@/components/effect/EffectRoot";

/**
 * Client adapter: the page component is a function, so it must be imported
 * inside the client bundle rather than passed from a Server Component. The
 * route resolves the alternative, its translations, the related links and the
 * marketplace CTA, so both branches render one snapshot.
 */
export function EffectMarketingAlternativeDetailPage({
  apiBaseUrl,
  content,
}: {
  apiBaseUrl: string;
  content: AlternativeDetailProps;
}) {
  const props = useMemo<Component.Props<typeof AlternativeDetailPage>>(
    () => content,
    [content],
  );

  return (
    <EffectRoot
      component={AlternativeDetailPage}
      props={props}
      apiBaseUrl={apiBaseUrl}
    />
  );
}
