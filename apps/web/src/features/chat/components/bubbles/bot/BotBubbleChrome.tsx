/**
 * The chrome around a bot bubble: the avatar pinned to the lane, and the
 * footer with follow-ups, the timestamp and the actions row. Split out of
 * ChatBubbleBot so the bubble itself stays readable.
 */

import { formatMessageTime } from "@shared/utils";
import * as m from "motion/react-m";
import type { ReactNode, RefObject } from "react";
import ChatBubble_Actions from "@/features/chat/components/bubbles/actions/ChatBubble_Actions";
import ChatBubble_Actions_Image from "@/features/chat/components/bubbles/actions/ChatBubble_Actions_Image";
import { GaiaPicture } from "@/features/chat/gaia/GaiaPicture";
import { GaiaSlot } from "@/features/chat/gaia/GaiaSlot";
import {
  MESSAGE_BREAK_DURATION_SECONDS,
  MESSAGE_BREAK_EASE_OUT_QUART,
} from "@/features/chat/utils/messageBreakUtils";
import type { ChatBubbleBotProps } from "@/types/features/chatBubbleTypes";

import FollowUpActions from "./FollowUpActions";

/** Beside the tail; GAIA is as tall as a one-line bubble. */
const AVATAR_PLACE = "absolute bottom-0 left-0 z-5";

/** The user's GAIA, pinned to the avatar lane: the living one beside the newest
 *  message, else a still that fades in with the last part of the turn (`delaySeconds`). */
export function BotBubbleAvatar({
  delaySeconds,
  isNewest,
}: Readonly<{ delaySeconds: number; isNewest: boolean }>) {
  if (isNewest) return <GaiaSlot name="reply" className={AVATAR_PLACE} />;
  return (
    <m.div
      className={AVATAR_PLACE}
      initial={{ opacity: 0, scale: 0.8 }}
      animate={{ opacity: 1, scale: 1 }}
      transition={{
        duration: MESSAGE_BREAK_DURATION_SECONDS,
        ease: MESSAGE_BREAK_EASE_OUT_QUART,
        delay: delaySeconds,
      }}
    >
      <GaiaPicture />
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
  /** The ways to answer the message, right under it. */
  answers?: ReactNode;
  loading: boolean;
  disableActions: boolean;
};

/** Follow-up chips, the timestamp and the hover-revealed actions row. */
export function BotBubbleFooter({
  actionsRef,
  answers,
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
  let rowClass = "opacity-100";
  if (disableActions) rowClass = "hidden";
  else if (loading) rowClass = "opacity-0!";
  return (
    <div className="ml-avatar-lane flex min-h-8 flex-col">
      {answers && <div className="pt-2">{answers}</div>}
      {hasFollowUps && (
        <FollowUpActions actions={follow_up_actions} loading={loading} />
      )}

      <div
        ref={actionsRef}
        className={`flex h-8 items-center gap-2 transition-all ${rowClass} ${disableActions ? "" : "invisible opacity-0"}`}
      >
        {date && !disableActions && (
          <span
            className="text-xs text-nowrap text-ink-ghost select-text"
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
