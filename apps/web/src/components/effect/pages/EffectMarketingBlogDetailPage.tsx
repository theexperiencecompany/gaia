"use client";

import type { Component } from "@effect/ui";
import {
  BlogDetailPage,
  type BlogDetailProps,
} from "@heygaia/effect-ui/pages/marketing/BlogDetailPage";
import { useMemo } from "react";
import { EffectRoot } from "@/components/effect/EffectRoot";

/**
 * Client adapter for `/blog/[slug]`: the route loads the post, its suggested
 * neighbours and the inline images' intrinsic sizes, so the page needs no
 * query and both branches paint the same article.
 */
export function EffectMarketingBlogDetailPage({
  apiBaseUrl,
  content,
}: {
  apiBaseUrl: string;
  content: BlogDetailProps;
}) {
  const props = useMemo<Component.Props<typeof BlogDetailPage>>(
    () => content,
    [content],
  );

  return (
    <EffectRoot
      component={BlogDetailPage}
      props={props}
      apiBaseUrl={apiBaseUrl}
    />
  );
}
