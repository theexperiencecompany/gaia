/** The client half of the conversation runtime (web, mobile): a store and a follower. Needs zustand. */
import {
  type ConversationFollower,
  type ConversationFollowPorts,
  createFrameFollower,
} from "./follow";
import { parseConversationEvent } from "./frames";

export type { ConversationFollower, ConversationFollowPorts } from "./follow";
export type {
  LiveConversation,
  LiveConversationState,
  QueuedSend,
  SavedConversation,
  SavedPage,
} from "./liveStore";
export { createLiveConversationStore } from "./liveStore";

/** Follow conversations, reading each frame line with the wire schema. */
export const createConversationFollower = (
  ports: ConversationFollowPorts,
): ConversationFollower => createFrameFollower(ports, parseConversationEvent);
