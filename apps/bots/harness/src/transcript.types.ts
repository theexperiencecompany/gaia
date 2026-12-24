/**
 * Typed schema for the JSONL transcript the harness emits.
 *
 * Every line of a transcript file is one {@link TranscriptEvent} serialized as
 * compact JSON. Tests (and the scenario runner) assert against this structure,
 * so it is the harness's public contract — keep it stable and additive.
 *
 * Events carry the *emulated* platform and the final, already-rendered payload
 * (run through that platform's real markdown converter), so a transcript is a
 * faithful record of exactly what the platform SDK would have received.
 */

import type { PlatformName } from "@gaia/shared/bots";

/** Fields stamped on every event by the recorder. */
export interface TranscriptEventBase {
  /** Emulated platform this event belongs to (e.g. `"telegram"`). */
  platform: PlatformName;
  /** Monotonic sequence number, starting at 0, incremented per event. */
  seq: number;
  /**
   * Milliseconds elapsed since the recorder was created, from a monotonic
   * clock (`performance.now`), so ordering is stable even if the wall clock
   * jumps.
   */
  t: number;
  /**
   * Wall-clock time of the event (epoch ms). `t` only orders one process's
   * events; this orders them against another sender's, e.g. the reply to a
   * "stop" sent while a run was still delivering.
   */
  at: number;
}

/** The inbound user message that started (or continued) a turn. */
export interface InboundEvent extends TranscriptEventBase {
  type: "inbound";
  /** Platform-native user id the message was injected as. */
  userId: string;
  /** Channel/conversation id (defaults to the user id for DM-style platforms). */
  channelId: string;
  /** Synthetic platform message id, the target a reaction to this message names. */
  messageId: string;
  /** The raw message text as the user "typed" it (pre-conversion). */
  text: string;
}

/** A brand-new message bubble delivered to the channel. */
export interface SendEvent extends TranscriptEventBase {
  type: "send";
  /** The chat the bubble was sent to: the user id for a DM. */
  channelId: string;
  /** Synthetic message id assigned by the harness. */
  messageId: string;
  /** Final rendered text the platform SDK would receive. */
  text: string;
  /** `text.length` — the value the platform's length cap is checked against. */
  length: number;
  /** The platform message this one answers natively, when the reply quotes one. */
  replyTo?: string;
}

/** An in-place edit of a previously-sent bubble. */
export interface EditEvent extends TranscriptEventBase {
  type: "edit";
  channelId: string;
  messageId: string;
  text: string;
  length: number;
}

/** A previously-sent bubble removed from the channel. */
export interface DeleteEvent extends TranscriptEventBase {
  type: "delete";
  channelId: string;
  messageId: string;
}

/** Typing / "thinking" indicator lifecycle. */
export interface TypingEvent extends TranscriptEventBase {
  type: "typing";
  state: "start" | "stop";
  /** On a start: the platform message being answered, where the follower named one. */
  answering?: string;
}

/** An ephemeral (invoker-only) message, e.g. an auth link in a public channel. */
export interface EphemeralEvent extends TranscriptEventBase {
  type: "ephemeral";
  /** The chat it was shown in, to its invoker only where the platform can. */
  channelId: string;
  text: string;
}

/** A card (`/help`, a connect prompt, an approval), as text for the emulated platform. */
export interface CardEvent extends TranscriptEventBase {
  type: "card";
  channelId: string;
  title?: string;
  /** The card's text rendering, converted for the emulated platform. */
  text: string;
}

/**
 * A backend-originated (proactive) message delivered through the real outbound
 * RabbitMQ consumer — recorded by the adapter's `deliverOutbound`.
 */
export interface OutboundDeliveryEvent extends TranscriptEventBase {
  type: "outbound-delivery";
  /** Platform-native destination id the backend addressed. */
  destinationId: string;
  /** Already-rendered text the consumer handed to the adapter. */
  text: string;
}

/**
 * A backend-originated file/photo delivered through the real outbound consumer —
 * recorded by the adapter's `deliverOutboundFile` after the bytes are fetched.
 */
export interface OutboundAttachmentEvent extends TranscriptEventBase {
  type: "outbound-attachment";
  /** Platform-native destination id the backend addressed. */
  destinationId: string;
  filename: string;
  /** Caption the platform shows beside the file; empty when the envelope carried none. */
  text: string;
  /** Byte length actually fetched — a failed download can't look like a success. */
  bytes: number;
  contentType: string;
  /** Set on a live photo, which later photo-edit events name. */
  messageId?: string;
}

/** A live photo's message showing another image and caption, in place. */
export interface PhotoEditEvent extends TranscriptEventBase {
  type: "photo-edit";
  destinationId: string;
  /** The outbound-attachment event's messageId: the photo that changed. */
  messageId: string;
  filename: string;
  text: string;
  bytes: number;
}

/** An emoji attached natively to an existing message — a live ack or an outbound reaction. */
export interface ReactionEvent extends TranscriptEventBase {
  type: "reaction";
  /** Platform-native destination (chat/channel/user) the reacted message lives in. */
  destinationId: string;
  /** Platform message id the emoji was attached to. */
  targetMessageId: string;
  emoji: string;
  /** GAIA's earlier reaction on that message, which this one replaces. */
  replaces: string | null;
}

/** A turn ended with the conversation parked on approvals GAIA asked the user about. */
export interface AwaitingApprovalEvent extends TranscriptEventBase {
  type: "awaiting-approval";
  conversationId: string;
  approvals: { approvalId: string; headline: string }[];
}

/** Discriminated union of every transcript event. */
/** A send or edit the emulated platform refused during a scripted outage. */
export interface PlatformFailureEvent extends TranscriptEventBase {
  type: "platform-failure";
  call: "send" | "edit";
  status: number;
}

export type TranscriptEvent =
  | AwaitingApprovalEvent
  | PlatformFailureEvent
  | InboundEvent
  | SendEvent
  | EditEvent
  | DeleteEvent
  | TypingEvent
  | EphemeralEvent
  | CardEvent
  | OutboundDeliveryEvent
  | OutboundAttachmentEvent
  | PhotoEditEvent
  | ReactionEvent;

/** Event payload before the recorder stamps `platform`, `seq`, and `t`. */
export type TranscriptEventInput =
  | Omit<AwaitingApprovalEvent, keyof TranscriptEventBase>
  | Omit<PlatformFailureEvent, keyof TranscriptEventBase>
  | Omit<InboundEvent, keyof TranscriptEventBase>
  | Omit<SendEvent, keyof TranscriptEventBase>
  | Omit<EditEvent, keyof TranscriptEventBase>
  | Omit<DeleteEvent, keyof TranscriptEventBase>
  | Omit<TypingEvent, keyof TranscriptEventBase>
  | Omit<EphemeralEvent, keyof TranscriptEventBase>
  | Omit<CardEvent, keyof TranscriptEventBase>
  | Omit<OutboundDeliveryEvent, keyof TranscriptEventBase>
  | Omit<OutboundAttachmentEvent, keyof TranscriptEventBase>
  | Omit<PhotoEditEvent, keyof TranscriptEventBase>
  | Omit<ReactionEvent, keyof TranscriptEventBase>;
