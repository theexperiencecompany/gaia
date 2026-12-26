/** Types of the bot conversation follower: what an adapter gives it, and what it hands back. */

import type {
  ApprovalRequested,
  BotDeliveryReport,
  MessageReaction,
  PartialReply,
  ReplyFile,
} from "../../api/generated";
import type { CardSourceEntry } from "../cards/registry";
import type { Card } from "../cards/types";
import type { PlatformName } from "../types";
import type { ReactionOutcome } from "../utils/reaction-outcome";

/** How a platform shows a reply: streamed into edited messages, or sent once final. */
export interface StreamingOptions {
  editIntervalMs: number;
  streaming: boolean;
  platform: PlatformName;
}

/** A message the follower posted, edited in place as its bubble grows. */
export interface SentBubble {
  /** The platform message id, kept in the delivery cursor while the bubble is still being written. */
  id: string;
  edit: (text: string) => Promise<void>;
}

/** A message an earlier follow left mid-bubble: finished by an edit, or deleted where it cannot be edited. */
export interface ReopenedBubble extends SentBubble {
  delete: () => Promise<void>;
}

/**
 * One conversation's chat on the platform, as the follower sees it. Text arrives
 * already rendered by the platform's markdown converter.
 */
export interface ConversationSurface {
  /** Posts a message; replyTo is a platform message id to answer natively, where the platform can. */
  send: (text: string, replyTo: string | null) => Promise<SentBubble>;
  /** Posts a structured card natively, where the platform supports interactive/rich cards. */
  sendCard?: (card: Card) => Promise<void>;
  /** Already-rendered text that opens each reply's first message: who it answers, in a shared chat. */
  replyPrefix?: string;
  /** A message an earlier follow posted in this chat and left mid-bubble, by its platform id. */
  reopen: (platformMessageId: string) => ReopenedBubble;
  /** Puts emoji on a platform message, replacing the emoji GAIA put there before. */
  react: (
    platformMessageId: string,
    emoji: string,
    replaces: string | null,
  ) => Promise<ReactionOutcome>;
  /** Starts the platform's typing indicator, on the user message being answered where the platform marks one; the returned function stops it. */
  startTyping: (answering: string | null) => () => void;
}

/** A photo message whose image and caption are swapped in place; page names the web page shown. */
export interface SentPhoto {
  replace: (
    url: string,
    caption: string,
    page: string | undefined,
  ) => Promise<void>;
}

/** A chat only the requester reads: their DM, which is the chat itself when they follow in one. */
export interface PrivateSurface {
  /** Sends rendered bubbles; where proactive messages are restricted they go as one. */
  sendNotice: (bubbles: string[]) => Promise<void>;
  /** Posts the image at url (a browser step's screenshot) as a photo later steps replace; absent where a message cannot be edited. */
  postLivePhoto?: (
    url: string,
    caption: string,
    page: string | undefined,
  ) => Promise<SentPhoto>;
}

/** The GAIA web pages a follower links to from a chat platform. */
export interface FollowLinks {
  /** The plans page a usage limit points to. */
  pricing: string;
}

/**
 * The surface a follower renders to: the adapter's chat, plus what the base adapter
 * adds for every platform, files and notices that may arrive outside a reply.
 */
export interface FollowSurface extends ConversationSurface {
  /** Uploads a session artifact a reply carries, addressed by its path under the session's artifacts/. */
  sendFile: (conversationId: string, file: ReplyFile) => Promise<void>;
  /** Prepares a card payload on the server (connect links, interactive button ids) before rendering. */
  prepareCard?: (
    entry: CardSourceEntry,
    conversationId: string,
  ) => Promise<CardSourceEntry>;
  /** Sends a notice's rendered bubbles; where proactive messages are restricted they go as one. */
  sendNotice: (bubbles: string[]) => Promise<void>;
  /** Sends a notice's image (a brief's edition) as a photo with its caption. */
  sendPhoto: (url: string, caption: string) => Promise<void>;
  /** Whether the platform would refuse a free-form message now (WhatsApp's 24 h window). */
  windowClosed: () => Promise<boolean>;
  /** The requester's own chat: a browser run's live link and live photo go there, even from a group. */
  requester: PrivateSurface;
  links: FollowLinks;
}

/** What a follower reports when it closes, for the follow's wide event. */
export interface FollowSummary {
  repliesDelivered: number;
  reactionsPlaced: number;
  noticesDelivered: number;
  filesDelivered: number;
}

/**
 * How far a follower put its conversation on the platform: every item through delivered_seq,
 * plus partial_reply, except owed_reactions: a reaction amends its message at no seq of its own.
 */
export interface DeliveryCursor {
  delivered_seq: number;
  partial_reply: PartialReply | null;
  owed_reactions: MessageReaction[];
}

/** One step of what a follower delivered, for the server's copy of its cursor. */
export type DeliveryReport = Required<Omit<BotDeliveryReport, "platform">>;

/** Where a follow starts, and where it reports each step of what it delivers. */
export interface FollowStart {
  /** Items at or below it were delivered by an earlier follow. */
  floor: number;
  /** The reply just past the floor that an earlier follow sent only its first bubbles of. */
  partialReply: PartialReply | null;
  /** Reactions logged that no follow has placed yet, on messages at or below the floor too. */
  owedReactions: readonly MessageReaction[];
  /** Reactions an earlier follow in this process put on the platform, which none places again. */
  placedReactions: readonly MessageReaction[];
  record: (report: DeliveryReport) => Promise<void>;
}

/** A followed conversation parked on approvals its follow asked the user about. */
export interface AwaitedDecision {
  conversationId: string;
  approvals: ApprovalRequested[];
}
