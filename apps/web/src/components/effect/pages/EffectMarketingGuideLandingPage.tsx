"use client";

import type { Component } from "@effect/ui";
import {
  type GuideData,
  GuideLandingPage,
} from "@heygaia/effect-ui/pages/marketing/GuideLandingPage";
import { useMemo } from "react";
import { EffectRoot } from "@/components/effect/EffectRoot";

/**
 * Client adapter for the six shared guide routes (`/ai-assistant-*`,
 * `/how-to-use-*`). The route loads `public/data/guides/{slug}.json` and hands
 * the same guide to this branch and to `GuideLanding`, so both render identical
 * copy; only the fields the page template reads are passed on.
 */
export function EffectMarketingGuideLandingPage({
  apiBaseUrl,
  guide,
}: {
  apiBaseUrl: string;
  guide: GuideData;
}) {
  const props = useMemo<Component.Props<typeof GuideLandingPage>>(
    () => ({
      breadcrumbName: guide.breadcrumbName,
      heading: guide.heading,
      answer: guide.answer,
      sections: guide.sections,
      steps: guide.steps,
      limits: guide.limits,
      faqs: guide.faqs,
      related: guide.related,
    }),
    [guide],
  );

  return (
    <EffectRoot
      component={GuideLandingPage}
      props={props}
      apiBaseUrl={apiBaseUrl}
    />
  );
}
