"use client";

import type { Component } from "@effect/ui";
import {
  ProfilePage,
  type ProfileProps,
} from "@heygaia/effect-ui/pages/profile/ProfilePage";
import { useMemo } from "react";
import { EffectRoot } from "@/components/effect/EffectRoot";

/**
 * Client adapter for the `/profile/[id]` preview. The card id is the route
 * param, so the Effect page and the React page read the same public card.
 */
export function EffectProfilePage({
  apiBaseUrl,
  cardId,
}: {
  apiBaseUrl: string;
  cardId: ProfileProps["cardId"];
}) {
  const props = useMemo<Component.Props<typeof ProfilePage>>(
    () => ({ cardId }),
    [cardId],
  );

  return (
    <EffectRoot component={ProfilePage} props={props} apiBaseUrl={apiBaseUrl} />
  );
}
