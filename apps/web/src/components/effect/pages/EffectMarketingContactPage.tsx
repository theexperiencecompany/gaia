"use client";

import type { Component } from "@effect/ui";
import {
  ContactPage,
  type ContactProps,
} from "@heygaia/effect-ui/pages/marketing/ContactPage";
import { useMemo } from "react";
import { EffectRoot } from "@/components/effect/EffectRoot";

/** Client adapter: the page component is a function, so it must be imported
 * inside the client bundle rather than passed from a Server Component. */
export function EffectMarketingContactPage({
  apiBaseUrl,
  turnstileSiteKey,
  initialType,
  initialTitle,
  initialDescription,
}: {
  apiBaseUrl: string;
  turnstileSiteKey: string;
  initialType: ContactProps["initialType"];
  initialTitle: ContactProps["initialTitle"];
  initialDescription: ContactProps["initialDescription"];
}) {
  const props = useMemo<Component.Props<typeof ContactPage>>(
    () => ({
      turnstileSiteKey,
      initialType,
      initialTitle,
      initialDescription,
    }),
    [turnstileSiteKey, initialType, initialTitle, initialDescription],
  );

  return (
    <EffectRoot component={ContactPage} props={props} apiBaseUrl={apiBaseUrl} />
  );
}
