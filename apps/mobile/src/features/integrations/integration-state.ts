import type { MyIntegrationItem } from "@gaia/shared/api/generated";
import { READ_ISSUE_CHIPS, SIGNED_OUT_CHIP } from "@gaia/shared/integrations";
import { integrationConnectionState } from "@gaia/shared/utils";

/** What keeps an integration from working, when something does. */
export function problemOf(integration: MyIntegrationItem): string | undefined {
  const state = integrationConnectionState(integration.status);
  if (state === "expired") return SIGNED_OUT_CHIP;
  if (state === "connected")
    return integration.readIssue
      ? READ_ISSUE_CHIPS[integration.readIssue]
      : undefined;
  return integration.instanceSetupRequired
    ? "Not set up on this server"
    : undefined;
}

export function canConnect({
  status,
  source,
  available,
  instanceSetupRequired,
}: MyIntegrationItem): boolean {
  const state = integrationConnectionState(status);
  return (
    state !== "connected" &&
    !instanceSetupRequired &&
    (source === "custom" || !!available || state !== "disconnected")
  );
}

/** Whether the user already has an integration, connected or not. */
export const isAdded = (
  integrations: readonly MyIntegrationItem[],
  integrationId: string,
): boolean =>
  integrations.some(
    ({ id, status }) =>
      id === integrationId &&
      integrationConnectionState(status) !== "disconnected",
  );
