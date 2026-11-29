"use client";

import type { Component } from "@effect/ui";
import {
  HomePage,
  type HomeProps,
} from "@heygaia/effect-ui/pages/marketing/HomePage";
import { useMemo } from "react";
import { EffectRoot } from "@/components/effect/EffectRoot";

/**
 * Client adapter: the page component is a function, so it must be imported
 * inside the client bundle rather than passed from a Server Component. The
 * route resolves the release, the plan catalogue, the explore workflows and
 * the contributors strip, so both branches render one snapshot.
 */
export function EffectMarketingHomePage({
  apiBaseUrl,
  content,
}: {
  apiBaseUrl: string;
  content: HomeProps;
}) {
  const props = useMemo<Component.Props<typeof HomePage>>(
    () => content,
    [content],
  );

  return (
    <EffectRoot component={HomePage} props={props} apiBaseUrl={apiBaseUrl} />
  );
}
