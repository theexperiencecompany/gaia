"use client";

import { useParams } from "next/navigation";

import ChatPage from "@/features/chat/components/interface/ChatPage";
import { GaiaStage } from "@/features/chat/gaia/GaiaStage";

/**
 * The chat screen for /c and /c/<id>, mounted by their shared layout: opening
 * another chat swaps it in place instead of waiting for the server's page. The
 * one living GAIA outlives the swap, so it can fly from one chat to the next.
 */
export function ChatRoute() {
  const { id } = useParams<{ id?: string }>();
  return (
    <GaiaStage>
      <ChatPage key={id ?? "new"} />
    </GaiaStage>
  );
}
