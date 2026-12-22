"use client";

import { sendingLoadingRow } from "@shared/conversation";
import {
  createContext,
  type ReactNode,
  useContext,
  useEffect,
  useRef,
  useState,
} from "react";
import { useLiveConversation } from "@/features/chat/live/liveConversationStore";
import { createActivityHold } from "@/features/mascot/utils/activityHold";
import {
  activityOf,
  endingOf,
  type MascotActivity,
} from "@/features/mascot/utils/mascotState";
import { useChatStore } from "@/stores/chatStore";

const RESTING: MascotActivity = { state: "idle" };
const ActivityContext = createContext<MascotActivity | null>(null);

/** What GAIA is acting out in the conversation on screen; null outside a chat. */
export const useMascotActivity = () => useContext(ActivityContext);

/** Follows the conversation on screen, so the GAIA inside act out what the server says is happening. */
export function MascotActivityProvider({
  children,
}: Readonly<{ children: ReactNode }>) {
  const conversationId = useChatStore((state) => state.activeConversationId);
  const { view, sends } = useLiveConversation(conversationId);
  const [shown, setShown] = useState(RESTING);
  const [hold] = useState(() => createActivityHold(setShown));
  // The conversation GAIA was busy in: its turn ends there, not in one opened meanwhile.
  const busyIn = useRef<string | null>(null);

  useEffect(() => {
    const loading = sendingLoadingRow(view, sends);
    if (loading.visible) {
      busyIn.current = conversationId;
      hold.set(activityOf(view, loading));
      return;
    }
    if (busyIn.current === null) return;
    const hasEndedHere = busyIn.current === conversationId;
    busyIn.current = null;
    hold.set(hasEndedHere ? { state: endingOf(view) } : RESTING);
  }, [view, sends, conversationId, hold]);

  useEffect(() => hold.stop, [hold]);

  return (
    <ActivityContext.Provider value={shown}>
      {children}
    </ActivityContext.Provider>
  );
}
