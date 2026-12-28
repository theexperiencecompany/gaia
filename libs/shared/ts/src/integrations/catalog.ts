import type { MyIntegrationItem } from "../api/generated";
import { INTEGRATION_STATE_ORDER } from "../utils/integrationStatus";

/** Whether a connected integration is still discovering its tools, as the server reports it. */
export function isSettingUpTools(integration: MyIntegrationItem): boolean {
  return (
    integration.status === "connected" && integration.toolsSetup === "running"
  );
}

/** Needs-attention first (expired, then created), then connected, then the rest. */
export function byConnectionStateThenName(
  a: MyIntegrationItem,
  b: MyIntegrationItem,
): number {
  const priorityA = INTEGRATION_STATE_ORDER[a.connectionState];
  const priorityB = INTEGRATION_STATE_ORDER[b.connectionState];

  if (priorityA !== priorityB) return priorityA - priorityB;
  return a.name.localeCompare(b.name);
}

/** Whether the user has added it: connected, needing a sign-in, or one of their own. */
export const isInUse = ({
  connectionState,
  source,
}: MyIntegrationItem): boolean =>
  connectionState !== "disconnected" || source === "custom";

/** Connecting asks for an API key instead of opening the service's sign-in. */
export const usesBearerAuth = ({
  authType,
  requiresAuth,
}: MyIntegrationItem): boolean => authType === "bearer" && !!requiresAuth;

/** Whether a custom integration is the user's own, or one they added from the marketplace. */
export function integrationOwnership(
  { source, createdBy, isPublic }: MyIntegrationItem,
  userId: string | undefined,
) {
  // The marketplace lists a published one without its maker's id: it is somebody's, not the user's.
  const isOwnIntegration =
    source === "custom" && !!createdBy && createdBy === userId;
  return {
    isOwnIntegration,
    isForkedIntegration:
      source === "custom" && !isOwnIntegration && (!!createdBy || !!isPublic),
  };
}
