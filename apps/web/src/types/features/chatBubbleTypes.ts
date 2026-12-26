import type {
  BotMessageData,
  SetImageDataType,
  UserMessageData,
} from "./baseMessageTypes";

// Chat bubble props extending base message data
/** Where a message of GAIA's is in the chat: the living GAIA is beside the newest, and says under a working one what it does now. */
export type BubbleTurn = "earlier" | "newest" | "working";

export interface ChatBubbleUserProps extends UserMessageData {}

export interface ChatBubbleBotProps extends BotMessageData {}

/** A bubble's neighbours from the same sender: a run reads as one group, chrome on its last bubble. */
export interface BubbleGrouping {
  withPrev: boolean;
  withNext: boolean;
}

// Re-export the SetImageDataType for backwards compatibility
export type { SetImageDataType };
