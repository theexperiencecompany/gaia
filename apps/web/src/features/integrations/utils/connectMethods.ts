import type {
  ConnectorCardInfo,
  CredentialField,
  KeyMethodCard,
} from "@shared/api/generated";

import type { CliLoginState, ConnectMethod, KeyCredentials } from "../types";

const LIVE_LOGIN_PHASES: ReadonlySet<CliLoginState["phase"]> = new Set([
  "starting",
  "waiting",
  "completing",
]);

/** A sign-in still under way, which the card keeps polling. */
export function isLiveLogin(login: CliLoginState | null | undefined): boolean {
  return !!login && LIVE_LOGIN_PHASES.has(login.phase);
}

/** An MCP server's one bearer token, drawn as a key method; connectors name their own fields. */
const MCP_TOKEN_FIELD = {
  name: "bearer_token",
  label: "API token",
  input: "secret",
} as const satisfies CredentialField;

const MCP_TOKEN_METHOD: KeyMethodCard = {
  kind: "key",
  fields: [MCP_TOKEN_FIELD],
  tokenUrl: null,
};

const METHOD_TAB_LABEL = {
  cli_login: "Sign in",
  key: "Use a key",
} as const satisfies Record<ConnectMethod["kind"], string>;

/** The ways to connect, best first; an MCP server (no connector) takes its one token. */
export function connectMethods(
  connector: ConnectorCardInfo | null,
): ConnectMethod[] {
  return connector ? connector.methods : [MCP_TOKEN_METHOD];
}

export function methodTabLabel(method: ConnectMethod): string {
  return METHOD_TAB_LABEL[method.kind];
}

/** A connector sends its fields by name; an MCP server sends its one token as the bearer token. */
export function keyCredentials(
  connector: ConnectorCardInfo | null,
  values: Record<string, string>,
): KeyCredentials {
  return connector
    ? { connector_fields: values }
    : { bearer_token: values[MCP_TOKEN_FIELD.name] };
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
