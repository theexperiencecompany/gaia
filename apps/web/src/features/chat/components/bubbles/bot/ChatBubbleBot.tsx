// ChatBubbleBot.tsx
import { timelineShows } from "@shared/conversation";
import { type ReactNode, useRef, useState } from "react";

import { SystemPurpose } from "@/features/chat/api/chatApi";
import MemoryIndicator from "@/features/chat/components/memory/MemoryIndicator";
import {
  type PartChoreography,
  resolvePartChoreography,
} from "@/features/chat/utils/messageBreakUtils";
import { shouldShowTextBubble } from "@/features/chat/utils/messageContentUtils";
import type {
  BubbleGrouping,
  ChatBubbleBotProps,
} from "@/types/features/chatBubbleTypes";
import { BotBubbleAvatar, BotBubbleFooter } from "./BotBubbleChrome";
import { describeBotBubbleContent } from "./botBubbleContent";
import ImageBubble from "./ImageBubble";
import TextBubble from "./TextBubble";
import { useActionsHover } from "./useActionsHover";

export type BubbleAvatar = "alive" | "still" | "away";

export default function ChatBubbleBot(
  props: ChatBubbleBotProps & {
    disableActions?: boolean;
    hideAvatar?: boolean;
    /** Where the user's GAIA is: alive beside its newest words, a picture beside older ones, or away at work in the loading row. */
    avatar?: BubbleAvatar;
    grouping?: BubbleGrouping;
    children?: ReactNode;
    /** Per-part reveal cadence; see TextBubble. */
    partChoreography?: PartChoreography;
  },
) {
  const {
    text,
    loading = false,
    message_id,
    pinned,
    image_data,
    date,
    memory_data,
    onOpenMemoryModal,
    isConvoSystemGenerated,
    systemPurpose,
    follow_up_actions,
    error,
    disableActions = false,
    hideAvatar = false,
    avatar = "still",
    grouping,
    children,
    onRetry,
    isRetrying,
  } = props;
  const partChoreography = resolvePartChoreography(props.partChoreography);

  // GAIA glides down lines that land with it; back from the loading row, it goes straight to the last.
  const [landsWithLines] = useState(avatar !== "away");
  const isLanding = avatar === "alive" || !!props.partChoreography;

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
    <TextBubble {...props} partChoreography={partChoreography} />
  );

  const itShouldShowTextBubble = shouldShowTextBubble(
    text,
    isConvoSystemGenerated,
    systemPurpose,
  );

  // A failed turn with no response text still shows the quiet error bubble.
  const { hasError, hasContent } = describeBotBubbleContent({
    text: text?.toString(),
    showsTextBubble: itShouldShowTextBubble,
    error,
    imageData: image_data,
    isConvoSystemGenerated,
    systemPurpose,
    showsTools: !!props.timeline && timelineShows(props.timeline),
    stopped: props.stopped,
    emailProcessingPurpose: SystemPurpose.EMAIL_PROCESSING,
  });

  // Nothing to show yet (or at all): ChatRenderer's loading indicator covers
  // a turn that is still waiting for its first content.
  if (!hasContent) return null;

  // The error bubble gets the same chrome as a text bubble (avatar + actions,
  // so Retry is reachable).
  const showBubbleChrome = itShouldShowTextBubble || hasError;
  const showAvatar =
    !hideAvatar && avatar !== "away" && !grouping?.withNext && showBubbleChrome;

  return (
    <div
      id={message_id}
      onMouseOver={handleMouseOver}
      onMouseOut={handleMouseOut}
      onFocus={handleMouseOver}
      onBlur={handleMouseOut}
      className={`relative flex flex-col ${grouping?.withPrev ? "mt-1.5" : ""}`}
    >
      {/*
        Alignment is structural, not per-message. Every bot bubble reserves
        the avatar lane via a constant left pad (same width as the `ml-avatar-lane`
        actions row below), so grouped bubbles can never drift sideways. The
        logo is an absolute overlay pinned to that lane — it never affects
        layout flow — and only the last bubble of a consecutive group (i.e.
        not grouped-with-next) actually renders it.
      */}
      <div className="relative">
        {showAvatar && (
          <BotBubbleAvatar
            cadence={landsWithLines && isLanding ? partChoreography : undefined}
            isNewest={avatar === "alive"}
          />
        )}

        <div
          className={`chatbubblebot_parent ${hideAvatar ? "" : "pl-avatar-lane"}`}
        >
          <div className="flex w-full flex-col gap-2">
            {memory_data && onOpenMemoryModal && (
              <MemoryIndicator
                memoryData={memory_data}
                onOpenModal={onOpenMemoryModal}
              />
            )}
            <div className="chat_bubble_container">{renderedComponent}</div>
          </div>
        </div>
      </div>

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
