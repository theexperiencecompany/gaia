import {
  copyText,
  REPLY_OUTCOME,
  SCREEN_ITEM_KIND,
  type ScreenItem,
  STOPPED_WORK,
  type StreamDraft,
} from "@shared/conversation";
import { useDeferredValue } from "react";
import { BASE_MESSAGE_SCHEMA } from "@/config/registries/baseMessageRegistry";
import ChatBubbleBot from "@/features/chat/components/bubbles/bot/ChatBubbleBot";
import { ChatAskCard } from "@/features/tasks/components/asks/ChatAskCard";
import type { ChatAsk } from "@/features/tasks/model/chatAsks.types";
import { cardsBeside, eachTaskOnce } from "@/features/tasks/model/chatCards";
import type { ChatBubbleBotProps } from "@/types/features/chatBubbleTypes";
import { AskPlace } from "./AskPlace";
import { NoticeLinks } from "./NoticeLinks";
import type { RowActions, RowLayout } from "./rows";

type GaiaItem = Extract<ScreenItem, { kind: "reply" | "work" | "notice" }>;

/** What one GAIA row shows, before the conversation's callbacks and its place among its neighbours. */
type GaiaContent = Partial<
  Omit<
    ChatBubbleBotProps,
    "text" | "setImageData" | "setOpenImage" | "onRetry" | "isRetrying"
  >
> & {
  message_id: string;
  bubbles: readonly string[];
  /** The item a retry starts from; null when the server names nothing to retry. */
  retryFrom: string | null;
};

/** A GAIA bubble's text as one copy or search reads it: its bubbles, a blank line apart. */
function itemContent(item: GaiaItem, draft: StreamDraft | null): GaiaContent {
  switch (item.kind) {
    case SCREEN_ITEM_KIND.REPLY: {
      const streamed = draft?.content;
      return {
        message_id: item.id,
        date: item.at,
        bubbles: streamed?.bubbles ?? item.bubbles,
        timeline: streamed?.timeline ?? item.timeline,
        follow_up_actions: [
          ...(streamed?.follow_up_actions ?? item.follow_up_actions),
        ],
        image_data: item.image ?? undefined,
        pinned: item.pinned,
        stopped: item.outcome === REPLY_OUTCOME.STOPPED,
        // With text shown, the bubble words this as the cut-short strip under it.
        error:
          item.outcome === REPLY_OUTCOME.FAILED
            ? (item.failure_line ?? undefined)
            : undefined,
        replyToMessage: item.quote ?? undefined,
        retryFrom: item.retry_target === null ? null : item.id,
      };
    }
    case SCREEN_ITEM_KIND.WORK:
      return {
        message_id: item.id,
        bubbles: [],
        timeline: item.timeline,
        image_data: item.image ?? undefined,
        stopped: STOPPED_WORK.has(item.status),
        retryFrom: item.retry_target === null ? null : item.id,
      };
    case SCREEN_ITEM_KIND.NOTICE:
      return {
        message_id: item.id,
        date: item.at,
        bubbles: item.bubbles,
        timeline: item.timeline,
        follow_up_actions: [...item.follow_up_actions],
        retryFrom: null,
      };
    default: {
      const unhandled: never = item;
      return unhandled;
    }
  }
}

const draftContent = (draft: StreamDraft): GaiaContent => ({
  message_id: draft.replyId ?? `draft:${draft.attemptId}`,
  bubbles: draft.content.bubbles,
  timeline: draft.content.timeline,
  follow_up_actions: [...draft.content.follow_up_actions],
  retryFrom: null,
});

/** What is left of a row beside the card of what GAIA asked with it: the card says its words. */
const besideAsk = (content: GaiaContent): GaiaContent => ({
  ...content,
  bubbles: [],
  follow_up_actions: [],
});

/** A GAIA row: a reply (settled or still streaming), a piece of work, or a notice. */
export function GaiaRow({
  item,
  draft,
  ask,
  actions,
  layout,
}: Readonly<{
  item: GaiaItem | null;
  draft: StreamDraft | null;
  /** What GAIA asked with it, in a task's chat. */
  ask?: ChatAsk;
  actions: RowActions;
  layout: RowLayout;
}>) {
  // One snapshot of the whole reply renders at a deferred priority: a burst of deltas becomes one
  // interruptible render (each markdown bubble sets state in an effect on new text), and no bubble
  // ever shows text ahead of or behind the others.
  const shownItem = useDeferredValue(item);
  const shownDraft = useDeferredValue(draft);
  let content: GaiaContent | null = null;
  if (shownItem) content = itemContent(shownItem, shownDraft);
  else if (shownDraft) content = draftContent(shownDraft);
  if (!content) return null;
  const isCard = ask !== undefined && !ask.isUnderMessage;
  if (isCard) content = besideAsk(content);
  content.cards = eachTaskOnce(
    actions.isTaskChat && shownItem?.kind === SCREEN_ITEM_KIND.WORK
      ? cardsBeside(shownItem)
      : (content.timeline?.cards ?? []),
  );
  const { retryFrom, ...shown } = content;
  const quiet =
    layout.compact || layout.isGroupedWithNext || layout.suppressForBusy;
  const bubble = (
    <ChatBubbleBot
      answers={ask?.isUnderMessage && <ChatAskCard ask={ask} />}
      {...BASE_MESSAGE_SCHEMA}
      {...shown}
      text={copyText(content.bubbles)}
      setImageData={actions.setImageData}
      setOpenImage={actions.setOpenImage}
      isConvoSystemGenerated={actions.isConvoSystemGenerated}
      systemPurpose={actions.systemPurpose}
      onRetry={retryFrom ? () => actions.onRetry(retryFrom) : undefined}
      isRetrying={actions.isRetrying}
      disableActions={quiet}
      follow_up_actions={quiet ? undefined : content.follow_up_actions}
      date={layout.isGroupedWithNext ? undefined : content.date}
      grouping={{
        withPrev: layout.isGroupedWithPrev,
        withNext: layout.isGroupedWithNext,
      }}
      hideAvatar={layout.compact}
      turn={layout.turn}
    >
      {shownItem?.kind === SCREEN_ITEM_KIND.NOTICE && (
        <NoticeLinks links={shownItem.links ?? []} />
      )}
    </ChatBubbleBot>
  );
  if (!isCard) return bubble;
  return (
    <>
      {bubble}
      <AskPlace isCompact={layout.compact}>
        <ChatAskCard ask={ask} />
      </AskPlace>
    </>
  );
}
