"use client";

import type { Component } from "@effect/ui";
import {
  FAQPage,
  type FaqItem,
} from "@heygaia/effect-ui/pages/marketing/FAQPage";
import { useMemo } from "react";
import { EffectRoot } from "@/components/effect/EffectRoot";

/** Client adapter: the page component is a function, so it must be imported
 * inside the client bundle rather than passed from a Server Component. */
export function EffectMarketingFAQPage({
  apiBaseUrl,
  faqs,
}: {
  apiBaseUrl: string;
  faqs: readonly FaqItem[];
}) {
  const props = useMemo<Component.Props<typeof FAQPage>>(
    () => ({ faqs }),
    [faqs],
  );

  return (
    <EffectRoot component={FAQPage} props={props} apiBaseUrl={apiBaseUrl} />
  );
}
