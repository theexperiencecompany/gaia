import { EffectChatConversationBranch } from "@/components/effect/EffectChatBranch";
import { EFFECT_UI_ENABLED } from "@/config/effectUi";
import ChatPage from "@/features/chat/components/interface/ChatPage";

const API_BASE_URL = process.env.NEXT_PUBLIC_API_BASE_URL ?? "/api/v1/";

interface ConversationPageProps {
  params: Promise<{ id: string }>;
  searchParams: Promise<{ effect?: string }>;
}

export default async function Page({
  params,
  searchParams,
}: ConversationPageProps) {
  const { effect } = await searchParams;

  // `?effect=1` is the migration preview; the React page stays the default
  // until the visual diff, axe, and E2E gates pass.
  if (effect === "1" && EFFECT_UI_ENABLED) {
    const { id } = await params;
    return <EffectChatConversationBranch id={id} apiBaseUrl={API_BASE_URL} />;
  }

  return <ChatPage />;
}
