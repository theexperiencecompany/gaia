import { useQueryClient } from "@tanstack/react-query";
import { useParams, usePathname, useRouter } from "next/navigation";
import { createElement, useCallback, useEffect, useRef } from "react";
import { useCurrentUser } from "@/features/auth/hooks/useCurrentUser";
import { MarkdownRenderer } from "@/features/chat";
import { notificationKeys } from "@/features/notification/api/queryKeys";
import { taskPath } from "@/features/tasks/constants";
import { toast } from "@/lib/toast";
import { isSafeInternalPath } from "@/lib/url-safety";
import { wsManager } from "@/lib/websocket/WebSocketManager";
import { useChatStore } from "@/stores/chatStore";
import type {
  NotificationAction,
  NotificationView,
} from "@/types/features/notificationTypes";
import {
  ActionType,
  NotificationType,
} from "@/types/features/notificationTypes";

/** Every notification push the server sends; each one means the list changed. */
const NOTIFICATION_EVENTS = [
  "notification.delivered",
  "notification.updated",
  "notification.read",
  "notification.all_read",
] as const;

interface WebSocketMessage {
  type: (typeof NOTIFICATION_EVENTS)[number];
  notification?: NotificationView;
}

type AppRouter = ReturnType<typeof useRouter>;

function resolveToastFn(notifType: NotificationType) {
  switch (notifType) {
    case NotificationType.ERROR:
      return toast.error;
    case NotificationType.SUCCESS:
      return toast.success;
    case NotificationType.WARNING:
      return toast.warning;
    default:
      return toast.info;
  }
}

function buildRedirectAction(
  redirectAction: NotificationAction | undefined,
  router: AppRouter,
) {
  if (!redirectAction) return undefined;
  return {
    label: redirectAction.label,
    onClick: () => {
      const url = redirectAction.config?.redirect?.url;
      // Backend/LLM-driven payload — only navigate to safe
      // internal relative paths to prevent open redirects.
      if (url && isSafeInternalPath(url)) {
        router.push(url);
      } else if (url) {
        console.warn("[NotificationWS] Blocked unsafe redirect url:", url);
      }
    },
  };
}

function showDeliveredToast(notification: NotificationView, router: AppRouter) {
  if (!notification.content?.title) {
    toast.info("New notification", {
      description: "You have received a new notification",
    });
    return;
  }

  const actions = notification.content.actions ?? [];
  const redirectAction = actions.find((a) => a.type === ActionType.REDIRECT);
  const notifType = notification.type as NotificationType;
  const toastFn = resolveToastFn(notifType);

  toastFn(notification.content.title, {
    // The body is markdown, as the notification card renders it: links, lists, emphasis.
    description: notification.content.body
      ? createElement(MarkdownRenderer, {
          content: notification.content.body,
          className: "text-sm",
          hideCodeToolbar: true,
        })
      : "New notification received",
    duration: notifType === NotificationType.ERROR ? 15000 : 10000,
    action: buildRedirectAction(redirectAction, router),
  });
}

function handleDeliveredNotification(
  notification: NotificationView,
  router: AppRouter,
  isOnboarding: boolean,
  isInSight: (taskId: string) => boolean,
) {
  const about = notification.details;
  const taskId = about && "task_id" in about ? about.task_id : undefined;
  // It is on the page in front of them already.
  if (!isOnboarding && !(taskId && isInSight(taskId))) {
    showDeliveredToast(notification, router);
  }
}

export function useNotificationWebSocket() {
  const user = useCurrentUser();
  const isAuthenticated = !!user?.email;
  const queryClient = useQueryClient();
  const router = useRouter();
  const pathname = usePathname();
  // Ref keeps handleMessage stable so the ws listener isn't re-registered.
  const pathnameRef = useRef(pathname);
  const { id: openChatId } = useParams<{ id?: string }>();
  const openTaskId = useChatStore(
    ({ conversations }) =>
      conversations.find(({ id }) => id === openChatId)?.taskId,
  );
  const openTaskRef = useRef(openTaskId);
  useEffect(() => {
    pathnameRef.current = pathname;
    openTaskRef.current = openTaskId;
  });

  const handleMessage = useCallback(
    (msg: unknown) => {
      const message = msg as WebSocketMessage;
      // The server's list is the truth: a push only says it changed.
      void queryClient.invalidateQueries({ queryKey: notificationKeys.all });
      if (message.type === "notification.delivered" && message.notification) {
        const isOnboarding =
          pathnameRef.current?.includes("/onboarding") ?? false;
        handleDeliveredNotification(
          message.notification,
          router,
          isOnboarding,
          (taskId) =>
            pathnameRef.current?.endsWith(taskPath(taskId)) === true ||
            openTaskRef.current === taskId,
        );
      }
    },
    [queryClient, router],
  );

  const handleError = useCallback((error: Error) => {
    console.error("WebSocket connection error:", error);
  }, []);

  // react-doctor-disable-next-line effect-needs-cleanup -- the cleanup's off() loop mirrors the on() loop; the rule cannot pair loops
  useEffect(() => {
    if (!isAuthenticated) return;

    for (const event of NOTIFICATION_EVENTS) wsManager.on(event, handleMessage);
    wsManager.onError(handleError);

    return () => {
      for (const event of NOTIFICATION_EVENTS)
        wsManager.off(event, handleMessage);
      wsManager.offError(handleError);
    };
  }, [isAuthenticated, handleMessage, handleError]);

  return {
    isConnected: wsManager.isConnected,
  };
}
