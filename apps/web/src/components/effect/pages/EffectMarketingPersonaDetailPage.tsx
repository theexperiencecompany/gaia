"use client";

import type { Component } from "@effect/ui";
import {
  PersonaDetailPage,
  type PersonaDetailProps,
} from "@heygaia/effect-ui/pages/marketing/PersonaDetailPage";
import { useMemo } from "react";
import { EffectRoot } from "@/components/effect/EffectRoot";

/**
 * Client adapter: the page component is a function, so it must be imported
 * inside the client bundle rather than passed from a Server Component. The
 * route resolves the persona JSON, its translations, the marketplace
 * integrations and the related cards, so both branches render one snapshot.
 */
export function EffectMarketingPersonaDetailPage({
  apiBaseUrl,
  content,
}: {
  apiBaseUrl: string;
  content: PersonaDetailProps;
}) {
  const props = useMemo<Component.Props<typeof PersonaDetailPage>>(
    () => content,
    [content],
  );

  return (
    <EffectRoot
      component={PersonaDetailPage}
      props={props}
      apiBaseUrl={apiBaseUrl}
    />
  );
}
