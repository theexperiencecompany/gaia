import type { Metadata } from "next";

import { EffectChatBranch } from "@/components/effect/EffectChatBranch";
import { EFFECT_UI_ENABLED } from "@/config/effectUi";
import ChatPage from "@/features/chat/components/interface/ChatPage";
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

const API_BASE_URL = process.env.NEXT_PUBLIC_API_BASE_URL ?? "/api/v1/";

interface NewChatPageProps {
  searchParams: Promise<{ effect?: string }>;
}

export default async function CreateNewChatPage({
  searchParams,
}: NewChatPageProps) {
  const { effect } = await searchParams;

  // `?effect=1` is the migration preview; the React page stays the default
  // until the visual diff, axe, and E2E gates pass.
  if (effect === "1" && EFFECT_UI_ENABLED) {
    return <EffectChatBranch apiBaseUrl={API_BASE_URL} />;
  }

  return <ChatPage />;
}
