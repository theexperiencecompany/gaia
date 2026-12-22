"use client";

import { useParams } from "next/navigation";

import ChatPage from "@/features/chat/components/interface/ChatPage";

/**
 * The chat screen for /c and /c/<id>, mounted by their shared layout: opening
 * another chat swaps it in place instead of waiting for the server's page.
 */
export function ChatRoute() {
  const { id } = useParams<{ id?: string }>();
  return <ChatPage key={id ?? "new"} />;
}
