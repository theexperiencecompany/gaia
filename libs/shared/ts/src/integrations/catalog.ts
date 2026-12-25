import type { MyIntegrationItem } from "../api/generated";
import {
  INTEGRATION_STATE_ORDER,
  integrationConnectionState,
} from "../utils/integrationStatus";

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
  const priorityA =
    INTEGRATION_STATE_ORDER[integrationConnectionState(a.status)];
  const priorityB =
    INTEGRATION_STATE_ORDER[integrationConnectionState(b.status)];

  if (priorityA !== priorityB) return priorityA - priorityB;
  return a.name.localeCompare(b.name);
}

/** Connecting asks for an API key instead of opening the service's sign-in. */
export const usesBearerAuth = ({
  authType,
  requiresAuth,
}: MyIntegrationItem): boolean => authType === "bearer" && !!requiresAuth;

/** Whether a custom integration is the user's own, or one they added from the marketplace. */
export function integrationOwnership(
  { source, createdBy }: MyIntegrationItem,
  userId: string | undefined,
) {
  const isCustom = source === "custom" && !!createdBy;
  return {
    isOwnIntegration: isCustom && createdBy === userId,
    isForkedIntegration: isCustom && createdBy !== userId,
  };
}
