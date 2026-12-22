import type { MyIntegrationItem } from "@gaia/shared/api/generated";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import * as WebBrowser from "expo-web-browser";
import { useCallback } from "react";
import {
  fetchIntegrations,
  addIntegration as postAdd,
  connectIntegration as postConnect,
} from "../api/integrations-api";

const INTEGRATIONS_QUERY = {
  queryKey: ["integrations"],
  queryFn: fetchIntegrations,
};
const NONE: MyIntegrationItem[] = [];

interface ConnectOptions {
  bearerToken?: string;
  accountId?: string;
}

interface ConnectOutcome {
  /** "dismissed" when the service's sign-in closed before it finished. */
  status: "connected" | "dismissed" | "error";
  toolsCount: number | null;
}

export function useIntegrations() {
  const queryClient = useQueryClient();
  const {
    data: integrations = NONE,
    isPending,
    isError,
    refetch,
  } = useQuery({
    ...INTEGRATIONS_QUERY,
    staleTime: 30_000,
  });

  /** Runs the service's own sign-in when it asks for one, then reads the result from the user's list. */
  const finish = useCallback(
    async (
      id: string,
      started: {
        status: string;
        redirectUrl: string | null;
        toolsCount: number | null;
      },
    ): Promise<ConnectOutcome> => {
      if (started.status === "redirect" && started.redirectUrl)
        await WebBrowser.openBrowserAsync(started.redirectUrl);
      const latest = await queryClient.fetchQuery(INTEGRATIONS_QUERY);
      if (started.status === "redirect") {
        const isConnected = latest.some(
          (item) => item.id === id && item.status === "connected",
        );
        return {
          status: isConnected ? "connected" : "dismissed",
          toolsCount: null,
        };
      }
      return {
        status: started.status === "connected" ? "connected" : "error",
        toolsCount: started.toolsCount,
      };
    },
    [queryClient],
  );

  const connectIntegration = useCallback(
    async (id: string, { bearerToken, accountId }: ConnectOptions = {}) =>
      finish(
        id,
        await postConnect(id, {
          bearer_token: bearerToken,
          account_id: accountId,
        }),
      ),
    [finish],
  );
  const addIntegration = useCallback(
    async (id: string) => finish(id, await postAdd(id)),
    [finish],
  );

  return {
    integrations,
    isPending,
    isError,
    refetch,
    connectIntegration,
    addIntegration,
  };
}
