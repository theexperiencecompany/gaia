import { api } from "@/lib/api";

export const inAppNotificationsApi = {
  markAsRead: async (notificationId: string): Promise<unknown> =>
    api.post(`/notifications/${encodeURIComponent(notificationId)}/read`),
  bulkMarkAsRead: async (notificationIds: string[]): Promise<unknown> =>
    api.post("/notifications/bulk-actions", {
      notification_ids: notificationIds,
      action: "mark_read",
    }),
  executeAction: async (
    notificationId: string,
    actionId: string,
  ): Promise<unknown> =>
    api.post(
      `/notifications/${encodeURIComponent(notificationId)}/actions/${encodeURIComponent(actionId)}/execute`,
    ),
};
