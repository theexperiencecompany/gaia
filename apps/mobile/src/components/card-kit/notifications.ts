import type { ActionExecutionResponse } from "@gaia/shared/api/generated";
import { Alert, Linking } from "react-native";
import { api } from "@/lib/api";

const path = (id: string) => `/notifications/${encodeURIComponent(id)}`;

export const notificationsApi = {
  markAsRead: (id: string) => api.post(`${path(id)}/read`),
  bulkMarkAsRead: (ids: string[]) =>
    api.post("/notifications/bulk-actions", {
      notification_ids: ids,
      action: "mark_read",
    }),
  executeAction: (id: string, actionId: string) =>
    api.post<ActionExecutionResponse>(
      `${path(id)}/actions/${encodeURIComponent(actionId)}/execute`,
    ),
};

/** Leaving GAIA is one thing on a phone: the app that owns the address, or the browser. */
export function openUrl(url: string, _options: { newTab: boolean }): void {
  void Linking.openURL(url);
}

interface ConfirmRequest {
  title: string;
  message: string;
  confirmText: string;
  isDestructive: boolean;
}

function confirm({
  title,
  message,
  confirmText,
  isDestructive,
}: ConfirmRequest): Promise<boolean> {
  return new Promise((resolve) => {
    Alert.alert(
      title,
      message,
      [
        { text: "Cancel", style: "cancel", onPress: () => resolve(false) },
        {
          text: confirmText,
          style: isDestructive ? "destructive" : "default",
          onPress: () => resolve(true),
        },
      ],
      { cancelable: true, onDismiss: () => resolve(false) },
    );
  });
}

/** The system draws its own alert, so there is no dialog for the card to hold. */
export const useConfirm = () => ({ confirm, dialog: null });
