import {
  notificationsApi,
  openUrl,
  toast,
  useConfirm,
  useOpenPath,
} from "@card-kit/app";
import { useState } from "react";
import type { NotificationActionView } from "../api/generated";

const FULL_ADDRESS = /^https?:\/\//;

/** Whether an action's address leaves GAIA: a new tab, or another site. */
export function leavesApp(action: NotificationActionView): boolean {
  const redirect = action.config?.redirect;
  return Boolean(
    redirect && (redirect.open_in_new_tab || FULL_ADDRESS.test(redirect.url)),
  );
}

/** Runs a notification's buttons: a call the server makes, or somewhere to go. */
export function useNotificationActions({
  onSuccess,
}: {
  onSuccess?: () => void;
}) {
  const [loading, setLoading] = useState<string | null>(null);
  const openPath = useOpenPath();
  const { confirm, dialog } = useConfirm();

  const callApi = async (
    notificationId: string,
    action: NotificationActionView,
  ) => {
    const fallback = action.config?.api_call?.error_message;
    setLoading(action.id);
    try {
      const result = await notificationsApi.executeAction(
        notificationId,
        action.id,
      );
      if (!result.success) {
        toast.error(result.message || fallback || "Action failed");
        return;
      }
      toast.success(result.message);
      onSuccess?.();
    } catch (error) {
      console.error("Notification action failed:", error);
      toast.error(fallback || "Failed to execute action");
    } finally {
      setLoading(null);
    }
  };

  const follow = (action: NotificationActionView) => {
    const redirect = action.config?.redirect;
    if (!redirect?.url) toast.error("This button has no link to open");
    else if (leavesApp(action))
      openUrl(redirect.url, { newTab: Boolean(redirect.open_in_new_tab) });
    else openPath(redirect.url);
  };

  const executeAction = async (
    notificationId: string,
    action: NotificationActionView,
  ) => {
    if (action.type === "redirect") {
      follow(action);
      return;
    }
    if (action.type !== "api_call") {
      toast.error("This button isn't supported here");
      return;
    }
    const isAsked = action.requires_confirmation || action.confirmation_message;
    if (
      isAsked &&
      !(await confirm({
        title: "Confirm Action",
        message:
          action.confirmation_message ||
          "Are you sure you want to perform this action?",
        confirmText: "Continue",
        isDestructive: action.style === "danger",
      }))
    )
      return;
    await callApi(notificationId, action);
  };

  return { executeAction, loading, dialog };
}
