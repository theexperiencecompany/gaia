"use client";

import type { Component } from "@effect/ui";
import {
  DesktopLoginPage,
  type DesktopLoginProps,
} from "@heygaia/effect-ui/pages/auth/DesktopLoginPage";
import { useMemo } from "react";
import { EffectRoot } from "@/components/effect/EffectRoot";

/** Client adapter for the `/desktop-login` preview. */
export function EffectAuthDesktopLoginPage({
  apiBaseUrl,
  isSelfHosted,
  serverFormReason,
}: {
  apiBaseUrl: string;
  isSelfHosted: DesktopLoginProps["isSelfHosted"];
  serverFormReason: DesktopLoginProps["serverFormReason"];
}) {
  const props = useMemo<Component.Props<typeof DesktopLoginPage>>(
    () => ({ isSelfHosted, serverFormReason }),
    [isSelfHosted, serverFormReason],
  );

  return (
    <EffectRoot
      component={DesktopLoginPage}
      props={props}
      apiBaseUrl={apiBaseUrl}
    />
  );
}
