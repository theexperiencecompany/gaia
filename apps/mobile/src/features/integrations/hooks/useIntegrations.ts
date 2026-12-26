import type {
  ConnectIntegrationRequest,
  ConnectIntegrationResponse,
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
import { hold } from "@/lib/holds";
import {
  removeIntegration as deleteIntegration,
  fetchIntegrations,
  finishConnect,
  addIntegration as postAdd,
  connectIntegration as postConnect,
} from "../api/integrations-api";

export const INTEGRATIONS_QUERY = {
  queryKey: ["integrations"],
  queryFn: fetchIntegrations,
};
const NONE: MyIntegrationItem[] = [];

/** An MCP server's token, or a connector's key fields by name, and the account to sign back in. */
export type ConnectOptions = Partial<
  Pick<
    ConnectIntegrationRequest,
    "bearer_token" | "connector_fields" | "account_id"
  >
>;

/** Its error is why the server refused, in its own words; NEEDS_KEY when it wants an API key. */
type ConnectOutcome = Pick<
  ConnectIntegrationResponse,
  "toolsCount" | "error" | "accountLabel" | "message" | "credentialRefused"
> & {
  /** "dismissed" when the service's sign-in closed before it finished. */
  status: "connected" | "dismissed" | "error";
};

/** The server's answer to connecting an integration that takes an API key without one. */
export const NEEDS_KEY = "bearer_required";

/** The server's answer to a connect or an add; only a connect names the account. */
type StartedConnect = Omit<ConnectOutcome, "status" | "accountLabel"> &
  Pick<ConnectIntegrationResponse, "status" | "redirectUrl"> &
  Partial<Pick<ConnectIntegrationResponse, "accountLabel">>;

/** What a sign-in that ended outside the server's own answer has to say: nothing. */
const NO_ANSWER = {
  toolsCount: null,
  error: null,
  accountLabel: null,
  message: null,
  credentialRefused: false,
};
const DISMISSED = { ...NO_ANSWER, status: "dismissed" } as const;

/** One sign-in at a time: the system shows only one, whichever button started it. */
let isSigningIn = false;

async function oneSignIn(
  connect: () => Promise<ConnectOutcome>,
): Promise<ConnectOutcome> {
  if (isSigningIn) return DISMISSED;
  isSigningIn = true;
  const letGo = hold();
  try {
    return await connect();
  } finally {
    isSigningIn = false;
    letGo();
  }
}

interface IntegrationsOptions {
  /** Off while the server would refuse to say, such as before they have a plan. */
  isEnabled?: boolean;
}

export function useIntegrations({
  isEnabled = true,
}: IntegrationsOptions = {}) {
  const queryClient = useQueryClient();
  const {
    data: integrations = NONE,
    isPending,
    isError,
    error,
    refetch,
  } = useQuery({
    ...INTEGRATIONS_QUERY,
    enabled: isEnabled,
    staleTime: 30_000,
    // A sign-in can finish while another app is in front.
    refetchOnWindowFocus: true,
  });

  /** What GAIA can use has changed, so its tools are read again. */
  const refreshTools = (id: string) => {
    void queryClient.invalidateQueries({ queryKey: ["integrations", id] });
    void queryClient.invalidateQueries({ queryKey: ["tools"] });
  };

  /** Runs the service's own sign-in over the app when it asks for one, then brings the user's list up to date. */
  const finish = async (
    id: string,
    started: StartedConnect,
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
    refreshTools(id);
    if (signIn?.type === "success")
      return {
        ...NO_ANSWER,
        status: handback ? "connected" : readConnectReturn(signIn.url),
      };
    if (started.status === "redirect") {
      // Closed by hand: the sign-in may still have finished first.
      const isConnected = latest.some(
        (item) => item.id === id && item.status === "connected",
      );
      return {
        ...NO_ANSWER,
        status: isConnected ? "connected" : "dismissed",
      };
    }
    return {
      status: started.status === "connected" ? "connected" : "error",
      toolsCount: started.toolsCount,
      error: started.error,
      accountLabel: started.accountLabel ?? null,
      message: started.error ?? started.message,
      credentialRefused: started.credentialRefused,
    };
  };

  const connectIntegration = async (id: string, options: ConnectOptions = {}) =>
    oneSignIn(async () => {
      const takesKey = integrations.some(
        (item) => item.id === id && item.connectMethods.length > 0,
      );
      if (takesKey && !options.connector_fields && !options.bearer_token) {
        // Only a chat card asks for a connector's key on the phone; every other button opens the web's form.
        await Linking.openURL(
          webUrl(`/integrations?connect=${encodeURIComponent(id)}`),
        );
        return DISMISSED;
      }
      return finish(id, await postConnect(id, options));
    });
  const addIntegration = async (id: string, bearerToken?: string) =>
    oneSignIn(async () => finish(id, await postAdd(id, bearerToken)));
  const removeIntegration = async (id: string) => {
    await deleteIntegration(id);
    void queryClient.invalidateQueries({
      queryKey: INTEGRATIONS_QUERY.queryKey,
      exact: true,
    });
    refreshTools(id);
  };

  return {
    integrations,
    isPending,
    isError,
    error,
    refetch,
    connectIntegration,
    addIntegration,
    removeIntegration,
  };
}
