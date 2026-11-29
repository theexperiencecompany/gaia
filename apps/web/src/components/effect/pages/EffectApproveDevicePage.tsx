"use client";

import type { Component } from "@effect/ui";
import {
  ApproveDevicePage,
  type ApproveDeviceProps,
} from "@heygaia/effect-ui/pages/app/ApproveDevicePage";
import { useMemo } from "react";
import { EffectRoot } from "@/components/effect/EffectRoot";

/** The approve-device form, with the route's `?code=` prefill. */
export function EffectApproveDevicePage({
  apiBaseUrl,
  prefilledCode,
}: {
  apiBaseUrl: string;
  prefilledCode: string;
}) {
  const props = useMemo<Component.Props<typeof ApproveDevicePage>>(
    () => ({ prefilledCode }),
    [prefilledCode],
  );

  return (
    <EffectRoot
      component={ApproveDevicePage}
      props={props}
      apiBaseUrl={apiBaseUrl}
    />
  );
}

export type { ApproveDeviceProps };
