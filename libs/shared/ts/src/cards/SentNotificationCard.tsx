import { Box, Paragraph, Picture } from "@card-kit";
import { CheckmarkCircle02Icon, NotificationIcon } from "@icons";
import type { SentNotificationCard as SentNotificationData } from "../api/generated";
import {
  isNotificationChannel,
  NOTIFICATION_CHANNEL_ICONS,
  NOTIFICATION_CHANNEL_LABELS,
} from "../constants/channels";
import { surfaceVariants } from "./surface";

interface SentNotificationCardProps {
  send_notification_data: SentNotificationData;
}

export function SentNotificationCard({
  send_notification_data,
}: SentNotificationCardProps) {
  const { title, message, delivered_channels } = send_notification_data;
  const isDelivered = delivered_channels.length > 0;
  const shownChannels = delivered_channels.filter(isNotificationChannel);

  return (
    <Box className="mt-3 w-full max-w-sm">
      <Box className="mb-2 flex items-center gap-1.5 text-xs font-medium text-success">
        <CheckmarkCircle02Icon className="size-4" />
        Notification sent
      </Box>

      <Box
        className={surfaceVariants({
          size: "sm",
          className: "flex items-center gap-3 shadow-modal shadow-black/40",
        })}
      >
        {isDelivered ? (
          <Box className="flex shrink-0 -space-x-2">
            {shownChannels.map((channel, index) => {
              const icon = NOTIFICATION_CHANNEL_ICONS[channel];
              const label = NOTIFICATION_CHANNEL_LABELS[channel];
              return (
                <Picture
                  key={channel}
                  src={icon}
                  alt={label}
                  title={label}
                  width={44}
                  height={44}
                  className={`size-11 ${index % 2 === 0 ? "rotate-3" : "-rotate-3"}`}
                />
              );
            })}
          </Box>
        ) : (
          <Box className="flex size-11 shrink-0 items-center justify-center rounded-xl bg-control">
            <NotificationIcon className="size-6 text-ink-body" />
          </Box>
        )}

        <Box className="min-w-0 flex-1">
          <Paragraph className="truncate text-sm font-semibold text-ink-strong">
            {title}
          </Paragraph>
          <Paragraph className="mt-0.5 line-clamp-2 text-sm leading-snug text-ink-body">
            {message}
          </Paragraph>
          {!isDelivered && (
            <Paragraph className="mt-1 text-2xs text-ink-faint">
              Queued, waiting for a channel to confirm delivery
            </Paragraph>
          )}
        </Box>
      </Box>
    </Box>
  );
}
