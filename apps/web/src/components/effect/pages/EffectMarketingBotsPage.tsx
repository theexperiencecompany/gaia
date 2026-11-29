"use client";

import type { Component } from "@effect/ui";
import {
  BotsPage,
  type BotsProps,
} from "@heygaia/effect-ui/pages/marketing/BotsPage";
import { useMemo } from "react";
import { EffectRoot } from "@/components/effect/EffectRoot";

/** Client adapter: the page component is a function, so it must be imported
 * inside the client bundle rather than passed from a Server Component. */
export function EffectMarketingBotsPage({
  apiBaseUrl,
  bots,
  commandGroups,
  faqs,
  hosted,
}: {
  apiBaseUrl: string;
  bots: BotsProps["bots"];
  commandGroups: BotsProps["commandGroups"];
  faqs: BotsProps["faqs"];
  hosted: boolean;
}) {
  const props = useMemo<Component.Props<typeof BotsPage>>(
    () => ({ bots, commandGroups, faqs, hosted }),
    [bots, commandGroups, faqs, hosted],
  );

  return (
    <EffectRoot component={BotsPage} props={props} apiBaseUrl={apiBaseUrl} />
  );
}
