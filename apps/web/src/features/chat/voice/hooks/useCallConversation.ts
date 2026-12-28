import { useRoomContext } from "@livekit/components-react";
import type { TextStreamReader } from "livekit-client";
import { useCallback, useEffect } from "react";
import {
  CONVERSATION_ID_TOPIC,
  CONVERSATION_TITLE_TOPIC,
  LK_CHAT_TOPIC,
  VOICE_STREAM_TOPIC,
} from "@/features/chat/voice/topics";
import { track } from "@/lib/analytics";
import { db } from "@/lib/db/chatDb";
import { useChatStore } from "@/stores/chatStore";
import {
  useDiscoveredConversationId,
  useVoiceModeActions,
} from "@/stores/voiceModeStore";

/** The conversation id an event of the worker names, when it names one. */
function idIn(event: unknown): string | null {
  const id =
    typeof event === "object" && event !== null && "conversation_id" in event
      ? event.conversation_id
      : null;
  return typeof id === "string" && id ? id : null;
}

/** Keep the title the server gave the conversation, and list it when it is new. */
async function saveTitle(id: string, title: string): Promise<void> {
  const known = await db.getConversation(id);
  if (known?.description === title) return;
  const now = new Date();
  await db.putConversation({
    id,
    starred: false,
    awaitingApproval: false,
    isSystemGenerated: false,
    systemPurpose: null,
    isUnread: false,
    createdAt: now,
    ...known,
    title,
    description: title,
    updatedAt: now,
  });
  if (!known) track("feature:discovered", { feature: "voice_agent" });
}

/**
 * Tie the call to its conversation. The room only says which one it is; everything the chat shows, what you
 * said included, comes from the conversation's own events, as it does for a typed message.
 */
export function useCallConversation(): {
  say: (text: string) => Promise<void>;
} {
  const room = useRoomContext();
  const conversationId = useDiscoveredConversationId();
  const { setDiscoveredConversationId } = useVoiceModeActions();

  useEffect(() => {
    const listen = (topic: string, take: (text: string) => void) => {
      room.registerTextStreamHandler(topic, (reader: TextStreamReader) => {
        reader
          .readAll()
          .then((text) => {
            if (text) take(text);
          })
          .catch((error: unknown) =>
            console.error(`[voice] ${topic} could not be read`, error),
          );
      });
      return () => room.unregisterTextStreamHandler(topic);
    };
    const stops = [
      listen(CONVERSATION_ID_TOPIC, setDiscoveredConversationId),
      // The same id once more, should the one above get lost.
      listen(VOICE_STREAM_TOPIC, (text) => {
        const id = idIn(JSON.parse(text));
        if (id) setDiscoveredConversationId(id);
      }),
    ];
    return () => {
      for (const stop of stops) stop();
    };
  }, [room, setDiscoveredConversationId]);

  useEffect(() => {
    if (!conversationId) return;
    useChatStore.getState().setActiveConversationId(conversationId);
    // As for a typed first message: the address changes, and the page stays as it is.
    if (/\/c\/?$/.test(globalThis.location.pathname))
      globalThis.history.replaceState({}, "", `/c/${conversationId}`);
    room.registerTextStreamHandler(CONVERSATION_TITLE_TOPIC, (reader) => {
      reader
        .readAll()
        .then((title) => (title ? saveTitle(conversationId, title) : undefined))
        .catch((error: unknown) =>
          console.error("[voice] the title could not be saved", error),
        );
    });
    return () => room.unregisterTextStreamHandler(CONVERSATION_TITLE_TOPIC);
  }, [room, conversationId]);

  const say = useCallback(
    async (text: string) => {
      const said = text.trim();
      if (said)
        await room.localParticipant.sendText(said, { topic: LK_CHAT_TOPIC });
    },
    [room],
  );
  return { say };
}
