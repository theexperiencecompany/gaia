"use client";

import type { Component } from "@effect/ui";
import { BlogCreatePage } from "@heygaia/effect-ui/pages/marketing/BlogCreatePage";
import { useMemo } from "react";
import { EffectRoot } from "@/components/effect/EffectRoot";

/**
 * Client adapter for `/blog/create`. The form is self-contained: the page owns
 * the fields, the auto-slug and the markdown preview, so the route hands over
 * nothing but the API base every Effect root receives.
 */
export function EffectMarketingBlogCreatePage({
  apiBaseUrl,
}: {
  apiBaseUrl: string;
}) {
  const props = useMemo<Component.Props<typeof BlogCreatePage>>(() => ({}), []);

  return (
    <EffectRoot
      component={BlogCreatePage}
      props={props}
      apiBaseUrl={apiBaseUrl}
    />
  );
}
