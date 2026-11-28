"use client";

import type { Component } from "@effect/ui";
import { LoginPage } from "@heygaia/effect-ui/pages/auth/LoginPage";
import { useMemo, useState } from "react";
import { EffectRoot } from "@/components/effect/EffectRoot";
import {
  getTimeOfDay,
  type TimeOfDay,
} from "@/features/landing/utils/timeOfDay";

/**
 * Client adapter for the local-auth `/login` preview. `AuthShell` picks its
 * wallpaper from the visitor's clock in a `useState` initializer, so the same
 * value is read once here and handed to the Effect page as a prop.
 */
export function EffectAuthLoginPage({ apiBaseUrl }: { apiBaseUrl: string }) {
  const [timeOfDay] = useState<TimeOfDay>(() => getTimeOfDay());
  const props = useMemo<Component.Props<typeof LoginPage>>(
    () => ({ timeOfDay }),
    [timeOfDay],
  );

  return (
    <EffectRoot component={LoginPage} props={props} apiBaseUrl={apiBaseUrl} />
  );
}
