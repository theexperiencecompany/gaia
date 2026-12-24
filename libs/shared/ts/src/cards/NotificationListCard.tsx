import {
  Accordion,
  accordionVariants,
  Box,
  Button,
  Chip,
  Paragraph,
  ScrollShadow,
  Text,
  toneVariants,
} from "@card-kit";
import { notificationsApi, toast } from "@card-kit/app";
import { NotificationIcon } from "@icons";
import { useMemo, useState } from "react";
import type { NotificationView } from "../api/generated";
import { NotificationCard } from "./NotificationCard";
import { surfaceVariants } from "./surface";

const accordionStyles = accordionVariants({ variant: "light" });

interface NotificationListCardProps {
  notifications: NotificationView[];
  title: string;
}

/** The list with what was marked read here laid over it, so a fresh list from the server still shows. */
function useReadable(notifications: NotificationView[]) {
  const [readAt, setReadAt] = useState<Record<string, string>>({});
  const [isMarkingAll, setIsMarkingAll] = useState(false);
  const list = useMemo(
    () =>
      notifications.map((item) =>
        readAt[item.id]
          ? { ...item, status: "read" as const, read_at: readAt[item.id] }
          : item,
      ),
    [notifications, readAt],
  );
  const unread = list.filter((item) => item.status === "delivered");

  const remember = (ids: string[]) => {
    const now = new Date().toISOString();
    setReadAt((prev) => ({
      ...prev,
      ...Object.fromEntries(ids.map((id) => [id, now])),
    }));
  };

  const markRead = async (id: string) => {
    try {
      await notificationsApi.markAsRead(id);
      remember([id]);
      toast.success("Notification marked as read");
    } catch (error) {
      console.error("Error marking notification as read:", error);
      toast.error("Failed to mark notification as read");
    }
  };

  const markAllRead = async () => {
    const ids = unread.map((item) => item.id);
    setIsMarkingAll(true);
    try {
      await notificationsApi.bulkMarkAsRead(ids);
      remember(ids);
      toast.success(`Marked ${ids.length} notifications as read`);
    } catch (error) {
      console.error("Error marking all notifications as read:", error);
      toast.error("Failed to mark all notifications as read");
    } finally {
      setIsMarkingAll(false);
    }
  };

  return { list, unread, markRead, markAllRead, isMarkingAll };
}

function NoNotifications() {
  return (
    <Box className="flex flex-col items-center justify-center p-8 text-center">
      <NotificationIcon className="mb-4 h-10 w-10 text-ink-ghost" />
      <Paragraph className="font-medium text-ink-body">
        No notifications found
      </Paragraph>
      <Paragraph className="mt-1 text-sm text-ink-muted">
        You're all caught up! New notifications will appear here.
      </Paragraph>
    </Box>
  );
}

export function NotificationListCard({
  notifications,
  title,
}: Readonly<NotificationListCardProps>) {
  const { list, unread, markRead, markAllRead, isMarkingAll } =
    useReadable(notifications);

  return (
    <Box
      className={surfaceVariants({
        pad: "none",
        className:
          "mx-auto w-full p-3 py-0 text-ink-strong transition-colors duration-300",
      })}
    >
      <Accordion
        className={accordionStyles.base()}
        defaultExpandedKeys={["notifications"]}
      >
        <Accordion.Item id="notifications">
          <Accordion.Heading>
            <Accordion.Trigger className={accordionStyles.trigger()}>
              <Box className="flex items-center gap-3">
                <NotificationIcon className="h-5 w-5 text-ink-muted" />
                <Text className="text-sm font-medium">{title}</Text>
                {list.length > 0 && (
                  <Chip
                    className={`bg-control ${toneVariants({ tone: "body" })}`}
                    size="sm"
                    variant="soft"
                  >
                    {list.length}
                  </Chip>
                )}
                {unread.length > 0 && (
                  <Chip
                    className="bg-tag-blue-soft text-tag-blue"
                    size="sm"
                    variant="soft"
                  >
                    {unread.length} unread
                  </Chip>
                )}
              </Box>
              <Accordion.Indicator className={accordionStyles.indicator()} />
            </Accordion.Trigger>
          </Accordion.Heading>
          <Accordion.Panel>
            <Box className={accordionStyles.content()}>
              {list.length === 0 ? (
                <NoNotifications />
              ) : (
                <Box className="flex flex-col gap-3">
                  {unread.length > 0 && (
                    <Box className="flex justify-end">
                      <Button
                        size="sm"
                        variant="default-soft"
                        onPress={() => void markAllRead()}
                        isPending={isMarkingAll}
                        tone="body"
                      >
                        Mark all read
                      </Button>
                    </Box>
                  )}
                  <ScrollShadow className="max-h-[60vh] space-y-2">
                    {list.map((notification) => (
                      <NotificationCard
                        key={notification.id}
                        notification={notification}
                        tone="inset"
                        clampBody
                        onMarkAsRead={markRead}
                      />
                    ))}
                  </ScrollShadow>
                  {unread.length > 0 && (
                    <Box className="border-t border-line-strong pt-3 text-sm text-ink-muted">
                      {unread.length} unread notification
                      {unread.length === 1 ? "" : "s"}
                    </Box>
                  )}
                </Box>
              )}
            </Box>
          </Accordion.Panel>
        </Accordion.Item>
      </Accordion>
    </Box>
  );
}
