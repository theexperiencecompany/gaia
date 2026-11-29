"use client";

import type { Component } from "@effect/ui";
import { DownloadPage } from "@heygaia/effect-ui/pages/marketing/DownloadPage";
import { EffectRoot } from "@/components/effect/EffectRoot";

/** The page takes no props: it detects the platform and asks for the release. */
const PROPS: Component.Props<typeof DownloadPage> = {};

/** Client adapter: the page component is a function, so it must be imported
 * inside the client bundle rather than passed from a Server Component. */
export function EffectMarketingDownloadPage({
  apiBaseUrl,
}: {
  apiBaseUrl: string;
}) {
  return (
    <EffectRoot
      component={DownloadPage}
      props={PROPS}
      apiBaseUrl={apiBaseUrl}
    />
  );
}
