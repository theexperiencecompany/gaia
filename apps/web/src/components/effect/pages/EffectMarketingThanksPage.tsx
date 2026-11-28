"use client";

import type { Component } from "@effect/ui";
import {
  ThanksPage,
  type ThanksProps,
} from "@heygaia/effect-ui/pages/marketing/ThanksPage";
import { useMemo } from "react";
import { EffectRoot } from "@/components/effect/EffectRoot";

export interface ThanksToolMetadata {
  title: string | null;
  description: string | null;
  favicon: string | null;
  website_name: string | null;
  website_image: string | null;
  url: string;
}

/** Client adapter: the page component is a function, so it must be imported
 * inside the client bundle rather than passed from a Server Component. */
export function EffectMarketingThanksPage({
  apiBaseUrl,
  tools,
  categories,
  metadata,
}: {
  apiBaseUrl: string;
  tools: ThanksProps["tools"];
  categories: readonly string[];
  metadata: Record<string, ThanksToolMetadata>;
}) {
  const props = useMemo<Component.Props<typeof ThanksPage>>(
    () => ({ tools, categories, metadata }),
    [tools, categories, metadata],
  );

  return (
    <EffectRoot component={ThanksPage} props={props} apiBaseUrl={apiBaseUrl} />
  );
}
