"use client";

import type { Component } from "@effect/ui";
import { InboxZeroPage } from "@heygaia/effect-ui/pages/marketing/InboxZeroPage";
import { EffectRoot } from "@/components/effect/EffectRoot";

/** The page takes no props, so one object keeps the root from remounting. */
const PROPS: Component.Props<typeof InboxZeroPage> = {};

/** Client adapter: the page component is a function, so it must be imported
 * inside the client bundle rather than passed from a Server Component. The
 * page's copy is a module constant in the package. */
export function EffectMarketingInboxZeroPage({
  apiBaseUrl,
}: {
  apiBaseUrl: string;
}) {
  return (
    <EffectRoot
      component={InboxZeroPage}
      props={PROPS}
      apiBaseUrl={apiBaseUrl}
    />
  );
}
