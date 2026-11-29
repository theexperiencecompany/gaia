"use client";

import type { Component } from "@effect/ui";
import {
  LinkPlatformPage,
  type LinkPlatformProps,
} from "@heygaia/effect-ui/pages/app/LinkPlatformPage";
import { useMemo } from "react";
import { EffectRoot } from "@/components/effect/EffectRoot";

/** The platform-link card, in its invalid or connect resting state. */
export function EffectLinkPlatformPage({
  apiBaseUrl,
  content,
}: {
  apiBaseUrl: string;
  content: LinkPlatformProps;
}) {
  const props = useMemo<Component.Props<typeof LinkPlatformPage>>(
    () => content,
    [content],
  );

  return (
    <EffectRoot
      component={LinkPlatformPage}
      props={props}
      apiBaseUrl={apiBaseUrl}
    />
  );
}
