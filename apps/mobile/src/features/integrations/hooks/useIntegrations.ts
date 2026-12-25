import type {
  AddIntegrationResponse,
  MyIntegrationItem,
} from "@gaia/shared/api/generated";
import {
  readConnectHandback,
  readConnectReturn,
} from "@gaia/shared/utils/connectReturn";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import * as WebBrowser from "expo-web-browser";
import { CONNECT_RETURN_URI } from "@/lib/constants";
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

export interface ConnectOptions {
  bearerToken?: string;
  accountId?: string;
}

/** Its error is why the server refused, in its own words; NEEDS_KEY when it wants an API key. */
type ConnectOutcome = Pick<AddIntegrationResponse, "toolsCount" | "error"> & {
  /** "dismissed" when the service's sign-in closed before it finished. */
  status: "connected" | "dismissed" | "error";
};

/** The server's answer to connecting an integration that takes an API key without one. */
export const NEEDS_KEY = "bearer_required";

type StartedConnect = Pick<
  AddIntegrationResponse,
  "status" | "redirectUrl" | "toolsCount" | "error"
>;

/** One sign-in at a time: the system shows only one, whichever button started it. */
let isSigningIn = false;

async function oneSignIn(
  connect: () => Promise<ConnectOutcome>,
): Promise<ConnectOutcome> {
  if (isSigningIn)
    return { status: "dismissed", toolsCount: null, error: null };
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
        status: handback ? "connected" : readConnectReturn(signIn.url),
        toolsCount: null,
        error: null,
      };
    if (started.status === "redirect") {
      // Closed by hand: the sign-in may still have finished first.
      const isConnected = latest.some(
        (item) => item.id === id && item.status === "connected",
      );
      return {
        status: isConnected ? "connected" : "dismissed",
        toolsCount: null,
        error: null,
      };
    }
    return {
      status: started.status === "connected" ? "connected" : "error",
      toolsCount: started.toolsCount,
      error: started.error,
    };
  };

  const connectIntegration = async (
    id: string,
    { bearerToken, accountId }: ConnectOptions = {},
  ) =>
    oneSignIn(async () =>
      finish(
        id,
        await postConnect(id, {
          bearer_token: bearerToken,
          account_id: accountId,
        }),
      ),
    );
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
