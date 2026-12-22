import type { Metadata } from "next";

import { generatePageMetadata } from "@/lib/seo";

export const metadata: Metadata = generatePageMetadata({
  title: "New Chat",
  description:
    "Start a new conversation with GAIA, your AI assistant designed to help with tasks, answer questions, and boost productivity.",
  path: "/c",
  keywords: [
    "AI chat",
    "chatbot",
    "conversational AI",
    "new conversation",
    "AI personal assistant",
  ],
});

/** ChatLayout renders the new chat; this route carries its metadata. */
export default function CreateNewChatPage() {
  return null;
}
