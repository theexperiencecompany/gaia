"use client";

import type { Component } from "@effect/ui";
import {
  type SignupMode,
  SignupPage,
} from "@heygaia/effect-ui/pages/auth/SignupPage";
import { useMemo, useState } from "react";
import { EffectRoot } from "@/components/effect/EffectRoot";
import {
  getTimeOfDay,
  type TimeOfDay,
} from "@/features/landing/utils/timeOfDay";

/**
 * Client adapter for the local-auth `/signup` preview. `mode` is the route's
 * `resolveSignupMode` answer and `invite` is its `?invite=` token; the
 * wallpaper's time of day is the visitor's clock, read once as `AuthShell`
 * reads it.
 */
export function EffectAuthSignupPage({
  apiBaseUrl,
  invite,
  mode,
}: {
  apiBaseUrl: string;
  invite: string | null;
  mode: SignupMode;
}) {
  const [timeOfDay] = useState<TimeOfDay>(() => getTimeOfDay());
  const props = useMemo<Component.Props<typeof SignupPage>>(
    () => ({ invite, mode, timeOfDay }),
    [invite, mode, timeOfDay],
  );

  return (
    <EffectRoot component={SignupPage} props={props} apiBaseUrl={apiBaseUrl} />
  );
}
