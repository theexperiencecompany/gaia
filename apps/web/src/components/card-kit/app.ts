/**
 * What a shared tool card may ask of the app it is in. The phone half
 * (apps/mobile/src/components/card-kit/app.ts) answers the same names.
 */

import { useRouter } from "next/navigation";
import { useDeployment } from "@/features/settings/hooks/useSetupStatus";
import { useImageDialog } from "@/stores/uiStore";
import { useUpgradeModalStore } from "@/stores/upgradeModalStore";

export { calendarApi } from "@/features/calendar/api/calendarApi";
export { chatApi as approvalsApi } from "@/features/chat/api/chatApi";
export { ConnectorConnect } from "@/features/integrations/components/ConnectorConnect";
export { InlineTerminal } from "@/features/integrations/components/ConnectorTerminal";
export { useIntegrationLookup } from "@/features/integrations/hooks/useIntegrationLookup";
export { mailApi } from "@/features/mail/api/mailApi";
export { supportApi } from "@/features/support/api/supportApi";
export { track } from "@/lib/analytics";
export { toast } from "@/lib/toast";
/** Puts text in the message box for the user to send. */
export { useAppendToInput } from "@/stores/composerStore";

export {
  ArtifactProgram,
  useArtifact,
  useArtifactViewer,
} from "./artifacts";
export { BriefMessage, FoldedBrief } from "./briefs";
export { browserApi, useBrowserSurface, useHandoffView } from "./browser";
export { devicesApi, useThisComputerSetup } from "./devices";
export { useSessionFile, useSessionFiles } from "./files";
export {
  InstanceSetupNotice,
  useAddCommunityIntegration,
  useConnectIntegration,
  useConnectorAccount,
  useIntegrationPages,
  useIntegrations,
  useRefreshIntegrations,
} from "./integrations";
export { useArrowKeys } from "./keys";
export { McpApp } from "./mcp-app";
export { notificationsApi, openUrl, useConfirm } from "./notifications";
export { LinkPreview, updateTodo, useUserTimezone } from "./todos";
export { DraftEditor, useWorkflowEditor } from "./workflows";

/** A card asks for its approval itself. */
export const isAskedAtMessageBox: boolean = false;

/** Opens an app path, such as "/integrations?connect=gmail". */
export function useOpenPath(): (path: string) => void {
  return useRouter().push;
}

export function useOpenImage(): (url: string) => void {
  return useImageDialog().openDialog;
}

/** Whether this deployment sells plans, and the way to them. */
export function usePlans() {
  const openModal = useUpgradeModalStore((s) => s.openModal);
  return {
    areSold: useDeployment().bills,
    open: (source: "rate_limit_card") =>
      openModal(undefined, { dismissible: true, source }),
  };
}
