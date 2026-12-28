import type { MyIntegrationItem } from "@shared/api/generated";
import type { IntegrationStatus } from "../types";

/**
 * The connection status of one integration, for surfaces outside the
 * integrations page.
 *
 * Carries the server's `connectionState`, not just `connected`: without it a caller
 * cannot tell an integration that was never set up from one whose grant died, and
 * renders a first-time "Connect" for both.
 */
export function findIntegrationStatus(
  items: readonly MyIntegrationItem[],
  integrationId: string,
): IntegrationStatus | undefined {
  const item = items.find(
    (i) => i.id.toLowerCase() === integrationId.toLowerCase(),
  );
  if (!item) return undefined;

  return {
    integrationId: item.id,
    connected: item.connectionState === "connected",
    status: item.status,
    connectionState: item.connectionState,
  };
}
