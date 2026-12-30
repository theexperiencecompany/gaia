import type { EventProperties } from "@gaia/shared/analytics/events";
import { ApiError } from "@shared/api";
import type { MyIntegrationItem } from "@shared/api/generated";
import { connectOutcomeMessage } from "@shared/cards/useConnectAttempt";
import { byConnectionStateThenName } from "@shared/integrations";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useMemo, useRef } from "react";
import { useAuth } from "@/features/auth/hooks/useAuth";
import { track } from "@/lib/analytics";
import { apiErrorMessage } from "@/lib/api/errorMessage";
import { isPlanRequired } from "@/lib/api/outcome";
import { openUrl } from "@/lib/open-url";
import { toast } from "@/lib/toast";
import { useKeyConnectStore } from "@/stores/keyConnectStore";
import { integrationsApi } from "../api/integrationsApi";
import { integrationQueries } from "../api/queries";
import { integrationKeys, invalidateIntegrationCaches } from "../api/queryKeys";
import {
  APP_LIMIT_ERROR_CODE,
  finishInBrowserMessage,
} from "../constants/connect";
import type {
  ConnectIntegrationOutcome,
  CreateCustomIntegrationRequest,
  CreateCustomIntegrationResponse,
  IntegrationConnectOptions,
  IntegrationStatus,
} from "../types";
import { findIntegrationStatus } from "../utils/catalog";

/** The failure's status and machine code for integration:error; never its message, which can echo user input. */
function integrationFailure(
  integration: string,
  error: unknown,
): EventProperties["integration:error"] {
  if (!(error instanceof ApiError)) return { integration };
  return { integration, status: error.status, error_code: error.code };
}

/** A connect that goes on in the key form, for a caller that reads only where it went. */
const openedForm = ({
  id,
  name,
}: MyIntegrationItem): ConnectIntegrationOutcome => ({
  status: "opened",
  integrationId: id,
  name,
  message: null,
  redirectUrl: null,
  toolsCount: null,
  accountLabel: null,
  error: null,
  credentialRefused: false,
});

/** The connect error's own copy (the API's words), or plain copy when the API never answered. */
function connectFailureMessage(
  error: unknown,
  integrationName: string,
): string {
  const fallback = `Couldn't connect ${integrationName}. Please try again.`;
  if (error instanceof ApiError) return apiErrorMessage(error) ?? fallback;
  return error instanceof Error && error.message ? error.message : fallback;
}

/** The toast's second line: how to make room, when the user's own apps are full. */
function connectFailureDetail(error: unknown): { description?: string } {
  if (!(error instanceof ApiError) || error.code !== APP_LIMIT_ERROR_CODE)
    return {};
  return { description: error.envelope?.fix ?? undefined };
}

export interface UseIntegrationsReturn {
  // Data
  integrations: MyIntegrationItem[];
  isLoading: boolean;
  /** No catalogue yet (first paint, or the fetch has not started): show placeholders. */
  isPending: boolean;
  error: Error | null;

  // Helpers
  getIntegrationStatus: (
    integrationId: string,
  ) => IntegrationStatus | undefined;

  // Actions
  /** Connects from any button: one that takes a key or a CLI sign-in opens its form instead. */
  connectIntegration: (
    integrationId: string,
    options?: IntegrationConnectOptions,
  ) => Promise<ConnectIntegrationOutcome>;
  /** For a caller that shows the connect's progress and outcome itself. */
  connectIntegrationWithoutToast: (
    integrationId: string,
    options?: IntegrationConnectOptions,
  ) => Promise<ConnectIntegrationOutcome>;
  /** Adds an app to the user's account and connects it. */
  connectAddableApp: (
    app: MyIntegrationItem,
  ) => Promise<ConnectIntegrationOutcome>;
  disconnectIntegration: (integrationId: string) => Promise<void>;
  createCustomIntegration: (
    request: CreateCustomIntegrationRequest,
  ) => Promise<CreateCustomIntegrationResponse>;
  deleteCustomIntegration: (integrationId: string) => Promise<void>;
  publishIntegration: (integrationId: string) => Promise<void>;
  unpublishIntegration: (integrationId: string) => Promise<void>;
}

/**
 * Single hook for managing all integrations (platform + custom). Each
 * integration's status is the server's; this hook only sorts for display.
 */
export const useIntegrations = (): UseIntegrationsReturn => {
  const queryClient = useQueryClient();
  // The catalog is personalized and requires auth, so gate it on
  // isAuthenticated — public pages (marketplace, use-cases) must not fire 401s
  // for anonymous visitors.
  const { isAuthenticated } = useAuth();

  const {
    data: myIntegrationsData,
    isLoading,
    isPending,
    error,
  } = useQuery({
    ...integrationQueries.mine(),
    enabled: isAuthenticated,
  });

  // Sorted by state (expired → created → connected → not_connected) then name.
  const integrations = useMemo(
    (): MyIntegrationItem[] =>
      (myIntegrationsData?.integrations ?? []).toSorted(
        byConnectionStateThenName,
      ),
    [myIntegrationsData],
  );

  // Read the latest integrations inside callbacks without making the callbacks
  // depend on the array — otherwise every refetch changes their identity and
  // churns consumers (e.g. the sidebar content rebuilt on every poll tick).
  const integrationsRef = useRef(integrations);
  useEffect(() => {
    integrationsRef.current = integrations;
  });

  // One integration's status, as the server reported it.
  const getIntegrationStatus = useCallback(
    (integrationId: string): IntegrationStatus | undefined =>
      findIntegrationStatus(integrationsRef.current, integrationId),
    [],
  );

  const openKeyConnect = useKeyConnectStore((s) => s.open);

  // One connect request: refreshes what it changed, and counts a failure.
  const attemptConnect = useCallback(
    async (
      integrationId: string,
      request: () => Promise<ConnectIntegrationOutcome>,
    ): Promise<ConnectIntegrationOutcome> => {
      try {
        const result = await request();
        if (result.status === "connected")
          invalidateIntegrationCaches(queryClient);
        return result;
      } catch (error) {
        track("integration:error", integrationFailure(integrationId, error));
        throw error;
      }
    },
    [queryClient],
  );

  // A connect with no toast; the caller shows its own progress and outcome.
  const connectIntegrationWithoutToast = useCallback(
    async (integrationId: string, options?: IntegrationConnectOptions) => {
      const result = await attemptConnect(integrationId, () =>
        integrationsApi.connectIntegration(integrationId, options),
      );
      // An app added with a key leaves the ones still to add.
      if (result.status === "connected")
        void queryClient.invalidateQueries({
          queryKey: integrationKeys.addable,
        });
      return result;
    },
    [attemptConnect, queryClient],
  );

  const connectWithToast = useCallback(
    async (
      integrationName: string,
      connect: () => Promise<ConnectIntegrationOutcome>,
    ): Promise<ConnectIntegrationOutcome> => {
      const toastId = toast.loading(`Connecting to ${integrationName}...`);

      try {
        const result = await connect();

        if (result.status === "connected") {
          toast.success(`Connected to ${result.name}`, { id: toastId });
        } else if (result.status === "redirecting") {
          // OAuth redirect in progress - dismiss toast, browser will navigate
          toast.dismiss(toastId);
        } else if (result.status === "opened") {
          toast.info(finishInBrowserMessage(integrationName), { id: toastId });
        } else {
          // Handle unexpected status (e.g., failed, pending, etc.)
          toast.error(connectOutcomeMessage(result), { id: toastId });
        }

        return result;
      } catch (error) {
        // The plans are already open over the page.
        if (isPlanRequired(error)) toast.dismiss(toastId);
        else
          toast.error(connectFailureMessage(error, integrationName), {
            id: toastId,
            ...connectFailureDetail(error),
          });
        throw error;
      }
    },
    [],
  );

  const connectIntegration = useCallback(
    async (
      integrationId: string,
      options?: IntegrationConnectOptions,
    ): Promise<ConnectIntegrationOutcome> => {
      const integration = integrationsRef.current.find(
        (i) => i.id.toLowerCase() === integrationId.toLowerCase(),
      );
      if (
        integration &&
        integration.connectMethods.length > 0 &&
        !options?.connector_fields
      ) {
        // It connects with a key or a sign-in only its form can take.
        openKeyConnect(integration);
        return openedForm(integration);
      }
      return connectWithToast(integration?.name || "Integration", () =>
        connectIntegrationWithoutToast(integrationId, options),
      );
    },
    [connectIntegrationWithoutToast, connectWithToast, openKeyConnect],
  );

  const connectAddableApp = useCallback(
    async (app: MyIntegrationItem) => {
      if (app.connectMethods.length > 0) {
        openKeyConnect(app);
        return openedForm(app);
      }
      try {
        return await connectWithToast(app.name, () =>
          attemptConnect(app.id, () =>
            integrationsApi.connectAddableApp(app.id),
          ),
        );
      } finally {
        // The app may be added even when its sign-in did not start.
        invalidateIntegrationCaches(queryClient);
        void queryClient.invalidateQueries({
          queryKey: integrationKeys.addable,
        });
      }
    },
    [attemptConnect, connectWithToast, openKeyConnect, queryClient],
  );

  // Disconnect integration
  const disconnectIntegration = useCallback(
    async (integrationId: string): Promise<void> => {
      try {
        await integrationsApi.disconnectIntegration(integrationId);
        toast.success("Integration disconnected");
        // Invalidate (not refetch) so the UI updates in the background while
        // the modal closes immediately.
        invalidateIntegrationCaches(queryClient);
        void queryClient.invalidateQueries({
          queryKey: integrationKeys.addable,
        });
      } catch (error) {
        toast.error(
          `Failed to disconnect: ${error instanceof Error ? error.message : "Unknown error"}`,
        );
        track("integration:error", integrationFailure(integrationId, error));
        throw error;
      }
    },
    [queryClient],
  );

  // Create custom integration mutation
  // Backend now auto-connects, so we need to refetch both integrations AND tools
  const createMutation = useMutation({
    mutationFn: integrationsApi.createCustomIntegration,
    onSuccess: () => invalidateIntegrationCaches(queryClient),
  });

  const createCustomIntegration = useCallback(
    async (request: CreateCustomIntegrationRequest) => {
      return await createMutation.mutateAsync(request);
    },
    [createMutation],
  );

  // Delete custom integration mutation
  const deleteMutation = useMutation({
    mutationFn: integrationsApi.deleteCustomIntegration,
    onSuccess: () => invalidateIntegrationCaches(queryClient),
  });

  const deleteCustomIntegration = useCallback(
    async (integrationId: string) => {
      await deleteMutation.mutateAsync(integrationId);
    },
    [deleteMutation],
  );

  // Publish custom integration
  const publishIntegration = useCallback(
    async (integrationId: string): Promise<void> => {
      const integration = integrationsRef.current.find(
        (i) => i.id.toLowerCase() === integrationId.toLowerCase(),
      );
      const integrationName = integration?.name || integrationId;

      const toastId = toast.loading(`Publishing ${integrationName}...`);

      try {
        const { publicUrl } =
          await integrationsApi.publishIntegration(integrationId);
        toast.success(`${integrationName} is in the marketplace`, {
          id: toastId,
        });

        if (typeof window !== "undefined") {
          // Navigate to the published integration's marketplace page. The full
          // reload refetches data, so an explicit refetch here would be wasted.
          openUrl(publicUrl, { newTab: false });
        }
      } catch (error) {
        toast.error(
          `Failed to publish: ${error instanceof Error ? error.message : "Unknown error"}`,
          { id: toastId },
        );
        throw error;
      }
    },
    [],
  );

  // Unpublish custom integration
  const unpublishIntegration = useCallback(
    async (integrationId: string): Promise<void> => {
      const integration = integrationsRef.current.find(
        (i) => i.id.toLowerCase() === integrationId.toLowerCase(),
      );
      const integrationName = integration?.name || integrationId;

      const toastId = toast.loading(`Unpublishing ${integrationName}...`);

      try {
        await integrationsApi.unpublishIntegration(integrationId);
        toast.success(`${integrationName} unpublished`, { id: toastId });
        queryClient.invalidateQueries({ queryKey: integrationKeys.all });
      } catch (error) {
        toast.error(
          `Failed to unpublish: ${error instanceof Error ? error.message : "Unknown error"}`,
          { id: toastId },
        );
        throw error;
      }
    },
    [queryClient],
  );

  return {
    integrations,
    isLoading,
    isPending,
    error: error as Error | null,
    getIntegrationStatus,
    connectIntegration,
    connectIntegrationWithoutToast,
    connectAddableApp,
    disconnectIntegration,
    createCustomIntegration,
    deleteCustomIntegration,
    publishIntegration,
    unpublishIntegration,
  };
};
