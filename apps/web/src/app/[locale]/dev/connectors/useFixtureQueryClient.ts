import type { MyIntegrationItem } from "@shared/api/generated";
import { QueryClient, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { CURRENT_USER_QUERY_KEY } from "@/features/auth/hooks/useCurrentUser";
import { integrationKeys } from "@/features/integrations/api/queryKeys";

import { accountsFor } from "./fixtures";

/**
 * A query client of its own for one gallery cell, seeded on the app's own keys.
 *
 * The signed-in user is copied from the app's client so ownership reads the same.
 */
export function useFixtureQueryClient(
  integrations: MyIntegrationItem[],
): QueryClient {
  const appClient = useQueryClient();
  const [client] = useState(() => {
    const seeded = new QueryClient({
      defaultOptions: {
        queries: {
          staleTime: Number.POSITIVE_INFINITY,
          retry: false,
          refetchOnWindowFocus: false,
        },
      },
    });
    const user = appClient.getQueryData(CURRENT_USER_QUERY_KEY);
    if (user) seeded.setQueryData(CURRENT_USER_QUERY_KEY, user);
    seeded.setQueryData(integrationKeys.me, {
      integrations,
      total: integrations.length,
    });
    for (const { id } of integrations) {
      seeded.setQueryData(integrationKeys.accounts(id), accountsFor(id));
      seeded.setQueryData(integrationKeys.tools(id), {
        integrationId: id,
        tools: [],
        count: 0,
      });
    }
    return seeded;
  });
  return client;
}
