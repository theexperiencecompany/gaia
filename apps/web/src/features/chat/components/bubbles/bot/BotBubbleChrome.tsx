/**
 * The chrome around a bot bubble: the avatar pinned to the lane, and the
 * footer with follow-ups, the timestamp and the actions row. Split out of
 * ChatBubbleBot so the bubble itself stays readable.
 */

import { formatMessageTime } from "@shared/utils";
import * as m from "motion/react-m";
import { type RefObject, useLayoutEffect, useRef, useState } from "react";
import ChatBubble_Actions from "@/features/chat/components/bubbles/actions/ChatBubble_Actions";
import ChatBubble_Actions_Image from "@/features/chat/components/bubbles/actions/ChatBubble_Actions_Image";
import {
  MESSAGE_BREAK_DURATION_SECONDS,
  MESSAGE_BREAK_EASE_OUT_QUART,
  type PartChoreography,
} from "@/features/chat/utils/messageBreakUtils";
import { ChatAvatarMascot } from "@/features/mascot/components/ChatAvatarMascot";
import type { ChatBubbleBotProps } from "@/types/features/chatBubbleTypes";

import FollowUpActions from "./FollowUpActions";

/** The user's GAIA in the avatar lane, beside the turn's last line. With a
 *  `cadence` it arrives beside the first line and glides down as the rest land. */
export function BotBubbleAvatar({
  cadence,
  isNewest,
}: Readonly<{ cadence?: PartChoreography; isNewest: boolean }>) {
  const ref = useRef<HTMLDivElement>(null);
  const [glide, setGlide] = useState<{ from: number; seconds: number }>();

  // Measured once, before the first paint: how far above the last line the first one is.
  useLayoutEffect(() => {
    const lines =
      ref.current?.parentElement?.querySelectorAll(".imessage-bubble");
    if (!cadence || !lines || lines.length < 2) return;
    const bottomOf = (line: Element) => line.getBoundingClientRect().bottom;
    setGlide({
      from: bottomOf(lines[0]) - bottomOf(lines[lines.length - 1]),
      seconds:
        (lines.length - 1) * cadence.staggerSeconds + cadence.durationSeconds,
    });
  }, []);

  return (
    <m.div
      ref={ref}
      className="absolute -bottom-0.75 left-0 z-5"
      initial={{ opacity: 0, scale: 0.8 }}
      animate={{ opacity: 1, scale: 1, y: glide ? [glide.from, 0] : 0 }}
      transition={{
        duration: MESSAGE_BREAK_DURATION_SECONDS,
        ease: MESSAGE_BREAK_EASE_OUT_QUART,
        y: { duration: glide?.seconds ?? 0, ease: "easeInOut" },
      }}
    >
      <ChatAvatarMascot isNewest={isNewest} />
    </m.div>
  );
}

type FooterProps = Pick<
  ChatBubbleBotProps,
  | "follow_up_actions"
  | "date"
  | "image_data"
  | "message_id"
  | "pinned"
  | "text"
  | "onRetry"
  | "isRetrying"
> & {
  actionsRef: RefObject<HTMLDivElement | null>;
  loading: boolean;
  disableActions: boolean;
};

/** Follow-up chips, the timestamp and the hover-revealed actions row. */
export function BotBubbleFooter({
  actionsRef,
  loading,
  disableActions,
  follow_up_actions,
  date,
  image_data,
  message_id,
  pinned,
  text,
  onRetry,
  isRetrying,
}: FooterProps) {
  const hasFollowUps = !!follow_up_actions && follow_up_actions.length > 0;
  const rowClass = disableActions
    ? "hidden"
    : loading
      ? "opacity-0!"
      : "opacity-100";
  return (
    <div className="ml-avatar-lane flex flex-col">
      {hasFollowUps && (
        <FollowUpActions actions={follow_up_actions} loading={loading} />
      )}

      <div
        ref={actionsRef}
        className={`flex flex-col transition-all ${rowClass}`}
        style={{
          opacity: disableActions ? 1 : 0,
          visibility: disableActions ? "visible" : "hidden",
        }}
      >
        {date && !disableActions && (
          <span
            className="flex flex-col p-1 py-2 text-xs text-nowrap text-zinc-400/40 select-text"
            suppressHydrationWarning
          >
            {formatMessageTime(date)}
          </span>
        )}

        {!disableActions &&
          (image_data ? (
            <ChatBubble_Actions_Image image_data={image_data} />
          ) : (
            <ChatBubble_Actions
              loading={loading}
              message_id={message_id}
              pinned={pinned}
              text={text}
              messageRole="assistant"
              onRetry={onRetry}
              isRetrying={isRetrying}
            />
          ))}
      </div>
    </div>
  );
}
