"use client";

import ChatPage from "@/features/chat/components/interface/ChatPage";
import { GaiaStage } from "@/features/chat/gaia/GaiaStage";

/**
 * The chat screen for /c and /c/<id>, mounted by their shared layout: opening
 * another chat keeps both the living GAIA and the composer/chat shell mounted
 * while ChatPage swaps the conversation id in place and snaps the scroller.
 */
export function ChatRoute() {
  return (
    <GaiaStage>
      <ChatPage />
    </GaiaStage>
  );
}
