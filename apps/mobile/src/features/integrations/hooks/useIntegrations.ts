import type {
  ConnectIntegrationRequest,
  MyIntegrationItem,
} from "@gaia/shared/api/generated";
import {
  readConnectHandback,
  readConnectReturn,
} from "@gaia/shared/utils/connectReturn";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import * as WebBrowser from "expo-web-browser";
import { Linking } from "react-native";
import { CONNECT_RETURN_URI, webUrl } from "@/lib/constants";
import {
  fetchIntegrations,
  finishConnect,
  addIntegration as postAdd,
  connectIntegration as postConnect,
} from "../api/integrations-api";

const INTEGRATIONS_QUERY = {
  queryKey: ["integrations"],
  queryFn: fetchIntegrations,
};
const NONE: MyIntegrationItem[] = [];

type ConnectOptions = Pick<
  ConnectIntegrationRequest,
  "connector_fields" | "account_id"
>;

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
    // A sign-in can finish while another app is in front.
    refetchOnWindowFocus: true,
  });

  /** Runs the service's own sign-in over the app when it asks for one, then brings the user's list up to date. */
  const finish = async (
    id: string,
    started: {
      status: string;
      redirectUrl: string | null;
      toolsCount: number | null;
    },
  ): Promise<ConnectOutcome> => {
    const signIn =
      started.status === "redirect" && started.redirectUrl
        ? await WebBrowser.openAuthSessionAsync(
            started.redirectUrl,
            CONNECT_RETURN_URI,
          )
        : null;
    const handback =
      signIn?.type === "success" ? readConnectHandback(signIn.url) : null;
    if (handback) await finishConnect(handback);
    const latest = await queryClient.fetchQuery({
      ...INTEGRATIONS_QUERY,
      staleTime: 0,
    });
    if (signIn?.type === "success")
      return {
        status: handback ? "connected" : readConnectReturn(signIn.url),
        toolsCount: null,
      };
    if (started.status === "redirect") {
      // Closed by hand: the sign-in may still have finished first.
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
  };

  const connectIntegration = async (
    id: string,
    options: ConnectOptions = {},
  ) => {
    const takesKey = integrations.some(
      (item) => item.id === id && item.connectMethods.length > 0,
    );
    if (takesKey && !options.connector_fields) {
      // Only a chat card asks for a key on the phone; every other button opens the web's form.
      await Linking.openURL(
        webUrl(`/integrations?connect=${encodeURIComponent(id)}`),
      );
      return {
        status: "dismissed" as const,
        toolsCount: null,
        accountLabel: null,
        message: null,
        credentialRefused: false,
      };
    }
    const started = await postConnect(id, options);
    const outcome = await finish(id, started);
    return {
      ...outcome,
      accountLabel: started.accountLabel,
      message: started.error ?? started.message,
      credentialRefused: started.credentialRefused,
    };
  };
  const addIntegration = async (id: string) => {
    const started = await postAdd(id);
    const outcome = await finish(id, started);
    return { ...outcome, needsKey: started.error === "bearer_required" };
  };

  return {
    integrations,
    isPending,
    isError,
    refetch,
    connectIntegration,
    addIntegration,
  };
}
