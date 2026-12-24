import { Box, Button, Heading, Hint, Markdown, Text } from "@card-kit";
import { FoldedBrief } from "@card-kit/app";
import { CheckmarkCircle02Icon, LinkSquare02Icon } from "@icons";
import { formatDistanceToNow } from "date-fns";
import type {
  ActionStyle,
  NotificationActionView,
  NotificationView,
} from "../api/generated";
import { ChevronRight } from "./brand-icons";
import { briefPath, notificationBrief } from "./brief";
import { NESTED_TONE, type SurfaceTone, surfaceVariants } from "./surface";
import { leavesApp, useNotificationActions } from "./useNotificationActions";

interface NotificationCardProps {
  notification: NotificationView;
  /**
   * Surface the card sits on: "raised" (zinc-800 card on the page background
   * or a zinc-900 panel) or "inset" (zinc-900 card inside a zinc-800 surface,
   * e.g. chat tool cards).
   */
  tone?: SurfaceTone;
  /** Clamp the body to two lines in dense contexts (popover, chat). */
  clampBody?: boolean;
  onMarkAsRead?: (id: string) => void | Promise<void>;
  onRefresh?: () => void;
}

const ACTION_BUTTON_VARIANT = {
  primary: "accent-soft",
  danger: "danger-soft",
  secondary: "default-soft",
} as const satisfies Record<ActionStyle, string>;

// The folded brief below already carries the headline, so the header names the kind.
const BRIEF_LABEL = "Briefing";

/** Done actions show a check; a redirect shows whether it leaves GAIA. */
function ActionIcon({ action }: Readonly<{ action: NotificationActionView }>) {
  if (action.executed) return <CheckmarkCircle02Icon className="size-3.5" />;
  if (action.type !== "redirect" || !action.config?.redirect) return null;
  return leavesApp(action) ? (
    <LinkSquare02Icon className="size-3.5" />
  ) : (
    <ChevronRight className="size-3.5" />
  );
}

/** The folded card already opens its brief, so an action pointing at that same brief is left out. */
function opensBrief(action: NotificationActionView, briefingId: string) {
  return action.config?.redirect?.url === briefPath(briefingId);
}

export function NotificationCard({
  notification,
  tone = "raised",
  clampBody = false,
  onMarkAsRead,
  onRefresh,
}: Readonly<NotificationCardProps>) {
  const { executeAction, loading, dialog } = useNotificationActions({
    onSuccess: onRefresh,
  });
  const { title, body } = notification.content;
  const brief = notificationBrief(notification);
  const actions = (notification.content.actions ?? []).filter(
    (action) => !brief || !opensBrief(action, brief.briefing_id),
  );
  const isUnread = notification.status === "delivered";

  return (
    <Box
      className={surfaceVariants({ tone, className: "w-full rounded-2xl p-4" })}
    >
      <Box className="min-w-0">
        <Box className="flex min-h-6 items-center gap-2">
          {/* w-0 keeps the title's length out of the panel scroller's width, so a long one truncates */}
          <Box className="flex w-0 min-w-0 flex-1 items-center gap-2">
            <Heading
              className={`min-w-0 truncate text-sm font-medium ${isUnread ? "text-zinc-100" : "text-zinc-400"}`}
            >
              {brief ? BRIEF_LABEL : title}
            </Heading>
            {isUnread && (
              <Box
                role="img"
                aria-label="Unread"
                className="size-1.5 shrink-0 rounded-full bg-accent"
              />
            )}
          </Box>
          <Text className="shrink-0 text-xs whitespace-nowrap text-zinc-500 tabular-nums">
            {formatDistanceToNow(new Date(notification.created_at), {
              addSuffix: true,
            })}
          </Text>
          {isUnread && onMarkAsRead && (
            <Hint text="Mark as read" className="-my-1 -mr-1.5 shrink-0">
              <Button
                isIconOnly
                size="sm"
                variant="ghost"
                tone="faint"
                hoverTone="accent"
                aria-label="Mark as read"
                onPress={() => void onMarkAsRead(notification.id)}
              >
                <CheckmarkCircle02Icon className="size-4" />
              </Button>
            </Hint>
          )}
        </Box>
        {brief ? (
          <Box className="mt-3 w-full max-w-56">
            <FoldedBrief card={brief} tone={NESTED_TONE[tone]} />
          </Box>
        ) : (
          <Markdown
            content={body}
            className={`mt-1 text-sm ${clampBody ? "line-clamp-2" : ""} ${isUnread ? "text-zinc-400" : "text-zinc-500"}`}
            hideCodeToolbar
          />
        )}
      </Box>

      {actions.length > 0 && (
        <Box className="mt-3 flex flex-wrap items-center gap-2">
          {actions.map((action) => (
            <Button
              key={action.id}
              size="sm"
              variant={ACTION_BUTTON_VARIANT[action.style]}
              shape="md"
              isDisabled={action.disabled || action.executed}
              isPending={loading === action.id}
              onPress={() => void executeAction(notification.id, action)}
            >
              {action.label}
              <ActionIcon action={action} />
            </Button>
          ))}
        </Box>
      )}
      {dialog}
    </Box>
  );
}
