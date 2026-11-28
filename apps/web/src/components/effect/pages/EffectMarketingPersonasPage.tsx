"use client";

import type { Component } from "@effect/ui";
import {
  PersonasPage,
  type PersonasPageProps,
} from "@heygaia/effect-ui/pages/marketing/PersonasPage";
import { useMemo } from "react";
import { EffectRoot } from "@/components/effect/EffectRoot";

/**
 * Client adapter: the page component is a function, so it must be imported
 * inside the client bundle rather than passed from a Server Component. The
 * route keeps the React page's hero/featured/other split and label lookups, so
 * both branches render one snapshot.
 */
export function EffectMarketingPersonasPage({
  apiBaseUrl,
  content,
}: {
  apiBaseUrl: string;
  content: PersonasPageProps;
}) {
  const props = useMemo<Component.Props<typeof PersonasPage>>(
    () => content,
    [content],
  );

  return (
    <EffectRoot
      component={PersonasPage}
      props={props}
      apiBaseUrl={apiBaseUrl}
    />
  );
}
