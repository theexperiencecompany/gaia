import type { ScreenRow } from "@shared/conversation";
import type { Dispatch, SetStateAction } from "react";
import type { SystemPurpose } from "@/features/chat/api/chatApi";
import type { OptimisticMessage } from "@/stores/chatStore";
import type {
  BubbleTurn,
  SetImageDataType,
} from "@/types/features/chatBubbleTypes";

/** A row of the chat: one the server's screen shows, or the first send of a conversation not created yet. */
export type ChatRow =
  | ScreenRow
  | { kind: "optimistic"; message: OptimisticMessage };

/** What every row's bubble can do, the same for the whole conversation. */
export interface RowActions {
  setImageData: Dispatch<SetStateAction<SetImageDataType>>;
  setOpenImage: Dispatch<SetStateAction<boolean>>;
  /** Retry from the row's item: its own message, or the one the server names as its retry target. */
  onRetry: (itemId: string) => void;
  isRetrying: boolean;
  isConvoSystemGenerated: boolean;
  systemPurpose?: SystemPurpose;
  /** What GAIA asks here is a card of the task the chat belongs to. */
  isTaskChat: boolean;
}

/** Where the row sits among its neighbours, and whether it is the turn still running. */
export interface RowLayout {
  isGroupedWithNext: boolean;
  isGroupedWithPrev: boolean;
  turn: BubbleTurn;
  suppressForBusy: boolean;
  compact: boolean;
}
