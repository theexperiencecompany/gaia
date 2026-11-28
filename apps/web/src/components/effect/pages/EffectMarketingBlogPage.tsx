"use client";

import type { Component } from "@effect/ui";
import {
  BlogPage,
  type BlogProps,
} from "@heygaia/effect-ui/pages/marketing/BlogPage";
import { useMemo } from "react";
import { EffectRoot } from "@/components/effect/EffectRoot";

/**
 * Client adapter: the page component is a function, so it must be imported
 * inside the client bundle rather than passed from a Server Component. The
 * route derives `content` from the same posts `BlogList` renders, including
 * the image dimensions `BlogCard` resolves on the server, so both branches
 * paint identical cards.
 */
export function EffectMarketingBlogPage({
  apiBaseUrl,
  content,
}: {
  apiBaseUrl: string;
  content: BlogProps;
}) {
  const props = useMemo<Component.Props<typeof BlogPage>>(
    () => content,
    [content],
  );

  return (
    <EffectRoot component={BlogPage} props={props} apiBaseUrl={apiBaseUrl} />
  );
}
