import type { MyIntegrationItem } from "@shared/api/generated";
import { integrationOwnership } from "@shared/integrations";

import { useCurrentUser } from "@/features/auth/hooks/useCurrentUser";

/** Whether the current user made this custom integration, or added someone else's. */
export const useIntegrationOwnership = (integration: MyIntegrationItem) =>
  integrationOwnership(integration, useCurrentUser()?.user_id);
