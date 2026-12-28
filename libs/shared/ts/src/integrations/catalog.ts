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

/**
 * Whether a custom integration is the user's own, or one they added from the marketplace.
 * The API names the creator only to that creator, so no createdBy means someone else made it.
 */
export function integrationOwnership(
  { source, createdBy }: MyIntegrationItem,
  userId: string | undefined,
) {
  const isCustom = source === "custom";
  const isOwnIntegration = isCustom && !!createdBy && createdBy === userId;
  return {
    isOwnIntegration,
    isForkedIntegration: isCustom && !isOwnIntegration,
  };
}
