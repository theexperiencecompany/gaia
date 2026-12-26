/**
 * What a shared tool card may ask of the app it is in: the phone half of
 * `@card-kit/app` (apps/web/src/components/card-kit/app.ts).
 */

import type {
  DevicePairApproveResponse,
  EventDeleteRequest,
  EventUpdateRequest,
  SendDraftResponse,
  SendEmailForm,
  SupportRequestCreate,
  SupportRequestSubmissionResponse,
} from "@gaia/shared/api/generated";
import { getUserTimezone } from "@gaia/shared/api/timezone";
import { normalizeCategoryName } from "@gaia/shared/icons";
import type { TodoUpdate } from "@gaia/shared/types";
import { readIntegrationsPath } from "@gaia/shared/utils/connectReturn";
import { useRouter } from "expo-router";
import { Linking } from "react-native";
import { toast } from "sonner-native";
import { useOpenPlans } from "@/features/billing/useOpenPlans";
import { useSellsPro } from "@/features/billing/usePlanOptions";
import { useConnectApp } from "@/features/integrations/hooks/useConnectApp";
import { useIntegrations } from "@/features/integrations/hooks/useIntegrations";
import { api, apiRequest } from "@/lib/api";
import { webUrl } from "@/lib/constants";

export { approvalsApi } from "@/features/chat/approvals-api";
export { useAppendToInput } from "@/features/chat/draft-store";
export { ArtifactProgram, useArtifact, useArtifactViewer } from "./artifacts";
export { BriefMessage, FoldedBrief } from "./briefs";
export { browserApi, useBrowserSurface, useHandoffView } from "./browser";
export { ConnectorConnect } from "./connector-connect";
export { useSessionFile, useSessionFiles } from "./files";
export { InlineTerminal } from "./inline-terminal";
export {
  InstanceSetupNotice,
  useAddCommunityIntegration,
  useConnectIntegration,
  useConnectorAccount,
  useIntegrationPages,
  useRefreshIntegrations,
} from "./integrations";
export { LinkPreview } from "./link-preview";
export { McpApp } from "./mcp-app";
export { notificationsApi, openUrl, useConfirm } from "./notifications";
export { DraftEditor, useWorkflowEditor } from "./workflows";
export { toast, useIntegrations };

/** The message box asks for approvals, one at a time; their cards only say more about them. */
export const isAskedAtMessageBox: boolean = true;

export const calendarApi = {
  deleteEventByAgent: async (
    event: EventDeleteRequest,
    options?: { silent?: boolean },
  ) => {
    await api.delete("/calendar/event", event);
    if (!options?.silent) toast.success("Event deleted successfully!");
  },
  updateEventByAgent: async (event: EventUpdateRequest) => {
    await api.put("/calendar/event", event);
    toast.success("Event updated successfully!");
  },
};

export const mailApi = {
  sendEmail: async (email: Omit<SendEmailForm, "attachments">) => {
    await apiRequest("/gmail/send", { method: "POST", form: { ...email } });
    toast.success("Email sent successfully");
  },
  sendDraft: (draftId: string) =>
    api.post<SendDraftResponse>(
      `/gmail/drafts/${encodeURIComponent(draftId)}/send`,
    ),
};

export const devicesApi = {
  approve: async (userCode: string) => {
    try {
      return await api.post<DevicePairApproveResponse>("/device/pair/approve", {
        user_code: userCode,
      });
    } catch (error) {
      toast.error("Could not approve this device");
      throw error;
    }
  },
};

/** Only GAIA's desktop app can set up the computer it runs on. */
export const useThisComputerSetup = () => null;

export const supportApi = {
  submitRequest: (request: SupportRequestCreate) =>
    api.post<SupportRequestSubmissionResponse>("/support/requests", request),
};

export function useIntegrationLookup() {
  const { integrations } = useIntegrations();
  const byId = new Map(
    integrations.map((item) => [normalizeCategoryName(item.id), item]),
  );
  const find = (id: string) => byId.get(normalizeCategoryName(id));
  return {
    getIntegrationName: (id: string) => find(id)?.name,
    getIntegrationIconUrl: (id: string) => find(id)?.iconUrl,
  };
}

export async function updateTodo(id: string, updates: TodoUpdate) {
  await api.put(`/todos/${encodeURIComponent(id)}`, updates);
}

export const useUserTimezone = () => getUserTimezone();

/** A phone has no arrow keys to step with. */
export function useArrowKeys(
  _isEnabled: boolean,
  _onStep: (step: number) => void,
): void {
  // nothing to listen to
}

/** App paths are web's: the phone has its own connect flow and apps list, and opens the rest on the web. */
export function useOpenPath() {
  const router = useRouter();
  const connectApp = useConnectApp();
  return (path: string) => {
    const target = readIntegrationsPath(path);
    if (!target) void Linking.openURL(webUrl(path));
    else if (target.connect) void connectApp({ id: target.connect });
    else if (target.id)
      router.push({ pathname: "/integrations", params: { id: target.id } });
    else router.push("/integrations");
  };
}

export function useOpenImage() {
  const router = useRouter();
  return (url: string) => router.push({ pathname: "/image", params: { url } });
}

/** Sold in the App Store only where the server sells it there; nothing points at the web's. */
export function usePlans() {
  const areSold = useSellsPro();
  const openPlans = useOpenPlans();
  return {
    areSold,
    open: (_source: "rate_limit_card") => openPlans("mobile_limit_card"),
  };
}

/** The catalog gives these events to the web alone, so the phone sends none. */
export function track(_event: string, _properties: object): void {
  // nothing to send
}
