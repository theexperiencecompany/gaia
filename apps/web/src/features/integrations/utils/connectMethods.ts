import type { ConnectorCardInfo, KeyMethodCard } from "@shared/api/generated";

import type { CliLoginState, ConnectMethod } from "../types";

const LIVE_LOGIN_PHASES: ReadonlySet<CliLoginState["phase"]> = new Set([
  "starting",
  "waiting",
  "completing",
]);

/** A sign-in still under way, which the card keeps polling. */
export function isLiveLogin(login: CliLoginState | null | undefined): boolean {
  return !!login && LIVE_LOGIN_PHASES.has(login.phase);
}

const METHOD_TAB_LABEL = {
  cli_login: "Sign in",
  key: "Use a key",
} as const satisfies Record<ConnectMethod["kind"], string>;

export function methodTabLabel(method: ConnectMethod): string {
  return METHOD_TAB_LABEL[method.kind];
}

/** The key method the connector's details describe, when it has one. */
export function firstKeyMethod(
  connector: ConnectorCardInfo,
): KeyMethodCard | null {
  return (
    connector.methods.find(
      (method): method is KeyMethodCard => method.kind === "key",
    ) ?? null
  );
}

/** Names the key a single field holds ("Get your personal access token"); several fields are one key. */
export function keyLinkLabel(method: KeyMethodCard): string {
  const [only, ...rest] = method.fields;
  return only && rest.length === 0 ? `Get your ${only.label}` : "Get your key";
}
