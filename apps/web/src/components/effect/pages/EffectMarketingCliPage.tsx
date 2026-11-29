"use client";

import type { Component } from "@effect/ui";
import {
  CliPage,
  type CliProps,
} from "@heygaia/effect-ui/pages/marketing/CliPage";
import { useMemo } from "react";
import { EffectRoot } from "@/components/effect/EffectRoot";

/** Client adapter: the page component is a function, so it must be imported
 * inside the client bundle rather than passed from a Server Component. */
export function EffectMarketingCliPage({
  apiBaseUrl,
  installCommands,
  faqs,
  requirements,
  selfHostDocsUrl,
  cliReferenceUrl,
  repoUrl,
}: {
  apiBaseUrl: string;
  installCommands: CliProps["installCommands"];
  faqs: CliProps["faqs"];
  requirements: CliProps["requirements"];
  selfHostDocsUrl: string;
  cliReferenceUrl: string;
  repoUrl: string;
}) {
  const props = useMemo<Component.Props<typeof CliPage>>(
    () => ({
      installCommands,
      faqs,
      requirements,
      selfHostDocsUrl,
      cliReferenceUrl,
      repoUrl,
    }),
    [
      installCommands,
      faqs,
      requirements,
      selfHostDocsUrl,
      cliReferenceUrl,
      repoUrl,
    ],
  );

  return (
    <EffectRoot component={CliPage} props={props} apiBaseUrl={apiBaseUrl} />
  );
}
