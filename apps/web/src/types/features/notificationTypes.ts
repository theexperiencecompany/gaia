import type {
  NotificationActionView,
  NotificationChannelView,
} from "@shared/api/generated";

export type {
  BulkActionRequest,
  NotificationView,
  PaginatedNotificationsResponse,
} from "@shared/api/generated";

import type { NotificationStatus as SharedNotificationStatus } from "@shared/types";

export enum NotificationType {
  INFO = "info",
  WARNING = "warning",
  ERROR = "error",
  SUCCESS = "success",
}

// Re-export shared enum as the canonical NotificationStatus for web
export {
  NotificationActionType as ActionType,
  NotificationStatus,
} from "@shared/types";

export type NotificationAction = NotificationActionView;

export enum BulkActions {
  MARK_READ = "mark_read",
  ARCHIVE = "archive",
}

/** A channel a notification is delivered on, as the API names it. */
export type DeliveryChannelType = NotificationChannelView["channel_type"];

// Hook options
export interface UseNotificationsOptions {
  status?: SharedNotificationStatus;
  limit?: number;
  offset?: number;
  channel_type?: DeliveryChannelType;
}
