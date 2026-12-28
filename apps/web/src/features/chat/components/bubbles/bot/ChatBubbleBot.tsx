// ChatBubbleBot.tsx
import { finishedPart } from "@shared/cards/thread/live-steps";
import { timelineShows } from "@shared/conversation";
import { type ReactNode, useMemo, useRef } from "react";

import { SystemPurpose } from "@/features/chat/api/chatApi";
import {
  type PartChoreography,
  resolvePartChoreography,
} from "@/features/chat/utils/messageBreakUtils";
import { shouldShowTextBubble } from "@/features/chat/utils/messageContentUtils";
import type {
  BubbleGrouping,
  BubbleTurn,
  ChatBubbleBotProps,
} from "@/types/features/chatBubbleTypes";
import { BotBubbleAvatar, BotBubbleFooter } from "./BotBubbleChrome";
import { describeBotBubbleContent } from "./botBubbleContent";
import ImageBubble from "./ImageBubble";
import TextBubble from "./TextBubble";
import { useActionsHover } from "./useActionsHover";

export default function ChatBubbleBot(
  props: ChatBubbleBotProps & {
    disableActions?: boolean;
    hideAvatar?: boolean;
    turn?: BubbleTurn;
    grouping?: BubbleGrouping;
    children?: ReactNode;
    /** Per-part reveal cadence; see TextBubble. */
    partChoreography?: PartChoreography;
  },
) {
  const {
    text,
    bubbles,
    loading = false,
    message_id,
    pinned,
    image_data,
    date,
    isConvoSystemGenerated,
    systemPurpose,
    follow_up_actions,
    error,
    disableActions = false,
    hideAvatar = false,
    turn = "earlier",
    grouping,
    children,
    onRetry,
    isRetrying,
  } = props;
  const partChoreography = resolvePartChoreography(props.partChoreography);
  // The call under way is in the line under a working message, not in its list yet.
  const timeline =
    turn === "working" && props.timeline
      ? finishedPart(props.timeline)
      : props.timeline;

  const actionsRef = useRef<HTMLDivElement>(null);
  const { handleMouseOver, handleMouseOut } = useActionsHover(
    actionsRef,
    disableActions,
  );

  // Not memoized on purpose: `props` is rebuilt every render, so a useMemo
  // keyed on it never hits. Render protection lives in ChatRenderer's row
  // memo (an unchanged server item keeps its identity).
  const renderedComponent = image_data ? (
    <ImageBubble {...props} image_data={image_data} />
  ) : (
    <TextBubble
      {...props}
      timeline={timeline}
      partChoreography={partChoreography}
    />
  );

  const itShouldShowTextBubble = shouldShowTextBubble(
    text,
    isConvoSystemGenerated,
    systemPurpose,
  );

  const logoDelay = useMemo(
    () =>
      itShouldShowTextBubble
        ? Math.max(0, (bubbles?.length ?? 0) - 1) *
          partChoreography.staggerSeconds
        : 0,
    [bubbles, itShouldShowTextBubble, partChoreography.staggerSeconds],
  );

  // A failed turn with no response text still shows the quiet error bubble.
  const { hasError, hasContent } = describeBotBubbleContent({
    text: text?.toString(),
    showsTextBubble: itShouldShowTextBubble,
    error,
    imageData: image_data,
    isConvoSystemGenerated,
    systemPurpose,
    showsTools: !!timeline && timelineShows(timeline),
    stopped: props.stopped,
    emailProcessingPurpose: SystemPurpose.EMAIL_PROCESSING,
  });

  // Nothing to show yet (or at all): ChatRenderer's loading indicator covers
  // a turn that is still waiting for its first content.
  if (!hasContent) return null;

  // The error bubble gets the same chrome as a text bubble (avatar + actions,
  // so Retry is reachable).
  const showBubbleChrome = itShouldShowTextBubble || hasError;
  // A "Used N tools" group opens its message, so right after another bubble or group it needs room to read as its own.
  const startsWithToolGroup = (props.timeline?.steps.length ?? 0) > 0;
  const gapAbove = startsWithToolGroup ? "mt-4" : "mt-1.5";
  const showAvatar = !hideAvatar && !grouping?.withNext && showBubbleChrome;

  return (
    <div
      id={message_id}
      onMouseOver={handleMouseOver}
      onMouseOut={handleMouseOut}
      onFocus={handleMouseOver}
      onBlur={handleMouseOut}
      className={`relative flex flex-col ${grouping?.withPrev ? gapAbove : ""}`}
    >
      {/*
        Alignment is structural, not per-message. Every bot bubble reserves
        the avatar lane via a constant left pad (same width as the `ml-avatar-lane`
        actions row below), so grouped bubbles can never drift sideways. The
        avatar is an absolute overlay pinned to that lane — it never affects
        layout flow — and only the last bubble of a consecutive group (i.e.
        not grouped-with-next) actually renders it.
      */}
      <div className="relative">
        {showAvatar && (
          <BotBubbleAvatar
            delaySeconds={logoDelay}
            isNewest={turn !== "earlier"}
          />
        )}

        <div
          className={`chatbubblebot_parent ${hideAvatar ? "" : "pl-avatar-lane"}`}
        >
          <div className="flex w-full flex-col gap-2">
            <div className="chat_bubble_container">{renderedComponent}</div>
          </div>
        </div>
      </div>

      {/* The room a footer would take, so the next message is as far off as ever. */}
      {!showBubbleChrome && !disableActions && <div className="h-8" />}
      {showBubbleChrome && (
        <BotBubbleFooter
          actionsRef={actionsRef}
          loading={!!loading}
          disableActions={disableActions}
          follow_up_actions={follow_up_actions}
          date={date}
          image_data={image_data}
          message_id={message_id}
          pinned={pinned}
          text={text}
          onRetry={onRetry}
          isRetrying={isRetrying}
        />
      )}

      {children}
    </div>
  );
}
