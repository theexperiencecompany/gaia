import type { IntegrationConnectionState } from "../api/generated";
import type {
  IntegrationConnectionData,
  IntegrationStatusValue,
} from "../types";

export type { IntegrationConnectionState } from "../api/generated";

/**
 * Collapse a bare backend status into a connection state, for a surface that has
 * only the status (the mobile app). The server sends every integration's own
 * `connectionState`; read that wherever the integration is at hand. Any value this
 * build does not know degrades to `disconnected`, so it never renders as usable.
 */
export function integrationConnectionState(
  status: IntegrationStatusValue | string | undefined,
): IntegrationConnectionState {
  switch (status) {
    case "connected":
      return "connected";
    case "created":
      return "pending";
    case "expired":
      return "expired";
    default:
      return "disconnected";
  }
}

/** What an `integration_connection_required` chat card asks the user to do. */
export type ConnectionPromptState = IntegrationConnectionState | "add_account";

/**
 * The state an `integration_connection_required` chat card renders.
 *
 * The payload's `expired` flag wins over the live integrations list: the
 * dead-account path expires the connection in the same turn it streams the
 * card, so the list is still reporting the pre-expiry status. An add-account
 * payload keeps its action on an integration the list reports as connected.
 * Messages streamed before either flag existed fall back to the list.
 */
export function connectionPromptState(
  prompt: Partial<Pick<IntegrationConnectionData, "expired" | "add_account">>,
  state: IntegrationConnectionState | undefined,
): ConnectionPromptState {
  if (prompt.expired) return "expired";
  if (prompt.add_account) return "add_account";
  return state ?? "disconnected";
}

/** Label for the button that resolves each state. */
export const CONNECT_ACTION_LABEL: Record<IntegrationConnectionState, string> =
  {
    connected: "Connected",
    pending: "Retry",
    expired: "Reconnect",
    disconnected: "Connect",
  };

/** Label for the status chip of each state, the same on every surface. */
export const CONNECTION_STATE_LABEL: Record<
  IntegrationConnectionState,
  string
> = {
  connected: "Connected",
  pending: "Not Connected",
  expired: "Expired",
  disconnected: "Not Connected",
};

/** Label for a connection prompt card's button. */
export const PROMPT_ACTION_LABEL: Record<ConnectionPromptState, string> = {
  ...CONNECT_ACTION_LABEL,
  add_account: "Add account",
};

/** Label for a key form that replaces a key the provider stopped accepting. */
export const REPLACE_KEY_ACTION_LABEL = "Save new key";

/** Display order: things needing the user's attention first, then the catalog. */
export const INTEGRATION_STATE_ORDER: Record<
  IntegrationConnectionState,
  number
> = {
  expired: 0,
  pending: 1,
  connected: 2,
  disconnected: 3,
};
