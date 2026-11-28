"use client";

import type { Component } from "@effect/ui";
import { AboutPage } from "@heygaia/effect-ui/pages/marketing/AboutPage";
import { EffectRoot } from "@/components/effect/EffectRoot";

/** The page takes no props, so one object keeps the root from remounting. */
const PROPS: Component.Props<typeof AboutPage> = {};

/** Client adapter: the page component is a function, so it must be imported
 * inside the client bundle rather than passed from a Server Component. */
export function EffectAboutPage({ apiBaseUrl }: { apiBaseUrl: string }) {
  return (
    <EffectRoot component={AboutPage} props={PROPS} apiBaseUrl={apiBaseUrl} />
  );
}
