"use client";

import type { Component } from "@effect/ui";
import { RedirectLoader } from "@heygaia/effect-ui/pages/auth/RedirectLoader";
import { useMemo, useState } from "react";
import { EffectRoot } from "@/components/effect/EffectRoot";
import {
  getTimeOfDay,
  type TimeOfDay,
} from "@/features/landing/utils/timeOfDay";

/**
 * Client adapter for the hosted `/login` and `/signup` preview: the
 * `RedirectLoader` screen before the WorkOS redirect. The redirect itself
 * stays in React.
 */
export function EffectAuthRedirectLoader({
  apiBaseUrl,
}: {
  apiBaseUrl: string;
}) {
  const [timeOfDay] = useState<TimeOfDay>(() => getTimeOfDay());
  const props = useMemo<Component.Props<typeof RedirectLoader>>(
    () => ({ timeOfDay }),
    [timeOfDay],
  );

  return (
    <EffectRoot
      component={RedirectLoader}
      props={props}
      apiBaseUrl={apiBaseUrl}
    />
  );
}
