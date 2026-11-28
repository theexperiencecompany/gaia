"use client";

import type { Component } from "@effect/ui";
import {
  ConnectPage,
  type ConnectProps,
} from "@heygaia/effect-ui/pages/connect/ConnectPage";
import { useMemo } from "react";
import { EffectRoot } from "@/components/effect/EffectRoot";

/**
 * Client adapter for the `/connect` preview. The form keeps its real POST, so
 * the Effect page needs the API's endpoint and the cookie's code, not a
 * session.
 */
export function EffectConnectPage({
  apiBaseUrl,
  action,
  code,
  invalidLinkMessage,
}: {
  apiBaseUrl: string;
  action: ConnectProps["action"];
  code: ConnectProps["code"];
  invalidLinkMessage: ConnectProps["invalidLinkMessage"];
}) {
  const props = useMemo<Component.Props<typeof ConnectPage>>(
    () => ({ action, code, invalidLinkMessage }),
    [action, code, invalidLinkMessage],
  );

  return (
    <EffectRoot component={ConnectPage} props={props} apiBaseUrl={apiBaseUrl} />
  );
}
