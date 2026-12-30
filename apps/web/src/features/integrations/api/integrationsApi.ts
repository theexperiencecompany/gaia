import type {
  CliLoginCodeRequest,
  ConnectIntegrationResponse,
  IntegrationCategory,
  UpdateIntegrationAccountRequest,
} from "@shared/api/generated";
import { CredentialRefusedError } from "@shared/cards/useConnectAttempt";
import { integrationPagePath } from "@/features/integrations/constants/connect";
import { api } from "@/lib/api/typed";
import { getElectronAPI } from "@/lib/electron/api";
import { requireSafeUrl } from "@/lib/url-safety";
import type {
  AddIntegrationOutcome,
  ConnectIntegrationOutcome,
  CreateCustomIntegrationRequest,
  IntegrationConnectOptions,
} from "../types";

/** The desktop app signs in through the person's own browser, on a GAIA link that browser may finish. */
const signInPlace = () => (getElectronAPI() ? "desktop" : "web");

/** The error a failed connect throws; a form clears only a key the service itself refused. */
function connectError(
  {
    error,
    credentialRefused,
  }: Pick<ConnectIntegrationResponse, "error" | "credentialRefused">,
  fallback: string,
): Error {
  const message = error || fallback;
  return credentialRefused
    ? new CredentialRefusedError(message)
    : new Error(message);
}

/** Go to an app's sign-in: this tab leaves for it, while the desktop app stays and opens a browser. */
function leaveForSignIn(redirectUrl: string): "redirecting" | "opened" {
  const safeUrl = requireSafeUrl(redirectUrl);
  const desktop = getElectronAPI();
  if (desktop) {
    desktop.openExternal(safeUrl);
    return "opened";
  }
  window.location.href = safeUrl;
  return "redirecting";
}

/** What is over once a connect leaves this address: an earlier sign-in's outcome, and the link that asked for this one. */
const SPENT_PARAMS = [
  "integration",
  "oauth_success",
  "oauth_error",
  "connect",
  "account",
] as const;

/** Where a connect brings the user back to: this page, asking for nothing again. */
function returnPath(): string {
  const url = new URL(window.location.href);
  for (const spent of SPENT_PARAMS) url.searchParams.delete(spent);
  return url.pathname + url.search;
}

/** What the page does with a connect's answer: leave for a sign-in, throw a failure, or report it. */
function settleConnect(
  response: ConnectIntegrationResponse,
): ConnectIntegrationOutcome {
  if (response.status === "redirect" && response.redirectUrl) {
    return { ...response, status: leaveForSignIn(response.redirectUrl) };
  }
  if (response.status === "error") {
    throw connectError(response, "Failed to connect integration");
  }
  return response;
}

export const integrationsApi = {
  /**
   * Get the configuration for all integrations from backend
   */
  getIntegrationConfig: async () => {
    try {
      return await api.get("/api/v1/integrations/config");
    } catch (error) {
      console.error("Failed to get integration config:", error);
      throw error;
    }
  },

  /**
   * Get the full catalog personalized for the user: every platform integration
   * plus the user's own custom ones, each annotated with connection status.
   * Per-tool schemas are not included — only `toolCount`. Fetch one
   * integration's tools on demand via `getIntegrationTools`.
   */
  getMyIntegrations: () => api.get("/api/v1/integrations/me"),

  /**
   * Get the full tool list for a single integration, on demand.
   */
  getIntegrationTools: (integrationId: string) =>
    api.get("/api/v1/integrations/{integration_id}/tools", {
      path: { integration_id: integrationId },
      silent: true,
    }),

  /**
   * Connect an integration using the unified backend endpoint.
   */
  connectIntegration: async (
    integrationId: string,
    options: IntegrationConnectOptions = {},
  ): Promise<ConnectIntegrationOutcome> => {
    if (typeof window === "undefined")
      return {
        status: "error",
        integrationId,
        name: "Unknown",
        message: null,
        redirectUrl: null,
        toolsCount: null,
        accountLabel: null,
        error: null,
        credentialRefused: false,
      };

    const response = await api.post(
      "/api/v1/integrations/connect/{integration_id}",
      {
        path: { integration_id: integrationId.toLowerCase() },
        body: {
          ...options,
          redirect_path: returnPath(),
          return_to: signInPlace(),
        },
      },
    );

    return settleConnect(response);
  },

  /** Each category's apps beyond the built-in ones: how many, and the first few; those the user added too when everything. */
  getAddableAppCategories: (everything: boolean) =>
    api.get("/api/v1/integrations/apps/categories", {
      query: { everything },
      silent: true,
    }),

  /** One page of the apps the user can still add. */
  getAddableApps: (
    query: string,
    category: IntegrationCategory | null,
    offset: number,
    everything: boolean,
  ) =>
    api.get("/api/v1/integrations/apps", {
      query: { q: query, category, offset, everything },
      silent: true,
    }),

  /** Add an app and start its sign-in; the caller shows a failure. */
  connectAddableApp: async (slug: string): Promise<ConnectIntegrationOutcome> =>
    settleConnect(
      await api.post("/api/v1/integrations/apps/{slug}/connect", {
        path: { slug },
        body: { redirect_path: returnPath(), return_to: signInPlace() },
        silent: true,
      }),
    ),

  /** Where the user's CLI sign-in for a connector is; null when none was started. */
  getCliLogin: (integrationId: string) =>
    api.get("/api/v1/integrations/{integration_id}/cli-login", {
      path: { integration_id: integrationId },
      silent: true,
      background: true,
    }),

  /** Start the connector's CLI sign-in, or get the one already under way. */
  startCliLogin: (integrationId: string) =>
    api.post("/api/v1/integrations/{integration_id}/cli-login", {
      path: { integration_id: integrationId },
      silent: true,
    }),

  /** Type the code the provider showed back into the waiting CLI. */
  submitCliLoginCode: (integrationId: string, body: CliLoginCodeRequest) =>
    api.post("/api/v1/integrations/{integration_id}/cli-login/code", {
      path: { integration_id: integrationId },
      body,
      silent: true,
    }),

  cancelCliLogin: (integrationId: string) =>
    api.delete("/api/v1/integrations/{integration_id}/cli-login", {
      path: { integration_id: integrationId },
      silent: true,
    }),

  /**
   * Disconnect an integration. The success toast is fired by the hook caller
   * (useIntegrations.disconnectIntegration) — don't double up here.
   */
  disconnectIntegration: async (integrationId: string): Promise<void> => {
    try {
      await api.delete("/api/v1/integrations/{integration_id}", {
        path: { integration_id: integrationId },
      });
    } catch (error) {
      console.error(`Failed to disconnect ${integrationId}:`, error);
      throw error;
    }
  },

  /** Every account the user connected to one integration, the primary marked. */
  getIntegrationAccounts: (integrationId: string) =>
    api.get("/api/v1/integrations/{integration_id}/accounts", {
      path: { integration_id: integrationId },
      silent: true,
    }),

  /** Make an account primary and/or rename it; an empty nickname clears it. */
  updateIntegrationAccount: (
    integrationId: string,
    accountId: string,
    body: UpdateIntegrationAccountRequest,
  ) =>
    api.patch("/api/v1/integrations/{integration_id}/accounts/{account_id}", {
      path: { integration_id: integrationId, account_id: accountId },
      body,
    }),

  /** Revoke one account; the last one out disconnects the integration. */
  removeIntegrationAccount: (integrationId: string, accountId: string) =>
    api.delete("/api/v1/integrations/{integration_id}/accounts/{account_id}", {
      path: { integration_id: integrationId, account_id: accountId },
    }),

  /**
   * Create a custom MCP integration.
   */
  createCustomIntegration: async (request: CreateCustomIntegrationRequest) => {
    try {
      return await api.post("/api/v1/integrations/custom", { body: request });
    } catch (error) {
      console.error("Failed to create custom integration:", error);
      throw error;
    }
  },

  deleteCustomIntegration: async (integrationId: string): Promise<void> => {
    try {
      await api.delete("/api/v1/integrations/custom/{integration_id}", {
        path: { integration_id: integrationId },
      });
    } catch (error) {
      console.error(
        `Failed to delete custom integration ${integrationId}:`,
        error,
      );
      throw error;
    }
  },

  /**
   * Publish a custom integration to the community marketplace
   */
  publishIntegration: (integrationId: string) =>
    api.post("/api/v1/integrations/custom/{integration_id}/publish", {
      path: { integration_id: integrationId },
    }),

  /**
   * Unpublish a custom integration from the marketplace
   */
  unpublishIntegration: (integrationId: string) =>
    api.post("/api/v1/integrations/custom/{integration_id}/unpublish", {
      path: { integration_id: integrationId },
    }),

  /**
   * Get public integration details by integration ID (no auth required)
   */
  getPublicIntegration: (integrationId: string) =>
    api.get("/api/v1/integrations/public/{identifier}", {
      path: { identifier: integrationId },
    }),

  /**
   * Add a public integration to user's workspace and trigger OAuth if needed
   */
  addIntegration: async (
    integrationId: string,
    options: IntegrationConnectOptions = {},
  ): Promise<AddIntegrationOutcome> => {
    if (typeof window === "undefined") {
      return {
        status: "error",
        integrationId,
        name: "",
        message: "Cannot add integration on server",
        redirectUrl: null,
        toolsCount: null,
        error: null,
        credentialRefused: false,
      };
    }

    const redirectPath = integrationPagePath(integrationId, { refresh: true });

    const response = await api.post(
      "/api/v1/integrations/public/{integration_id}/add",
      {
        path: { integration_id: integrationId },
        body: {
          ...options,
          redirect_path: redirectPath,
          return_to: signInPlace(),
        },
      },
    );

    if (response.status === "redirect" && response.redirectUrl) {
      return { ...response, status: leaveForSignIn(response.redirectUrl) };
    }

    // Return bearer_required as a special status instead of throwing
    if (response.status === "error" && response.error === "bearer_required") {
      return { ...response, status: "bearer_required" };
    }

    if (response.status === "error") {
      throw connectError(response, "Failed to add integration");
    }

    return response;
  },

  /**
   * Get community workflows related to an integration by slug or native ID
   */
  getRelatedWorkflows: (identifier: string, limit: number = 10) =>
    api.get("/api/v1/integrations/public/{identifier}/workflows", {
      path: { identifier },
      query: { limit },
      silent: true,
    }),
};
