"use client";

import type { Component } from "@effect/ui";
import { PrivacyPage } from "@heygaia/effect-ui/pages/marketing/PrivacyPage";
import { EffectRoot } from "@/components/effect/EffectRoot";

/** The page takes no props, so one object keeps the root from remounting. */
const PROPS: Component.Props<typeof PrivacyPage> = {};

/** Client adapter: the page component is a function, so it must be imported
 * inside the client bundle rather than passed from a Server Component. */
export function EffectMarketingPrivacyPage({
  apiBaseUrl,
}: {
  apiBaseUrl: string;
}) {
  return (
    <EffectRoot component={PrivacyPage} props={PROPS} apiBaseUrl={apiBaseUrl} />
  );
}
