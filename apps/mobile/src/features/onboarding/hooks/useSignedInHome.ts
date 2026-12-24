import type { OwnOnboardingStatus } from "@gaia/shared/api/generated";
import { useQuery } from "@tanstack/react-query";
import { useEffect } from "react";
import { useConversationListStore } from "@/features/chat/chat-stores";
import { api } from "@/lib/api";
import { useSessionStore } from "@/lib/session";
import { markOnboarded } from "../mark-onboarded";

/** The longest anyone looks at the logo before their chat opens. */
const PATIENCE_MS = 4_000;

type Standing = "new" | "known" | "unsure";

/** An older server cannot say whether they have ever talked to GAIA, so nobody is new there. */
async function askStanding(): Promise<Standing> {
  try {
    const { completed, has_conversations: hasConversations } =
      await api.get<OwnOnboardingStatus>("/onboarding/status", {
        timeoutMs: PATIENCE_MS,
      });
    if (completed || hasConversations) return "known";
    return hasConversations === false ? "new" : "unsure";
  } catch (error) {
    console.warn("[onboarding] could not ask who this is:", error);
    return "unsure";
  }
}

/**
 * Where a signed-in person opens. Onboarding is only for someone new: they have not finished
 * it and have never talked to GAIA, here or in any other app. Everyone else goes to their chat,
 * and so does anyone the server cannot be asked about in time.
 */
export function useSignedInHome(): "asking" | "chat" | "onboarding" {
  const userId = useSessionStore(({ session }) => session?.user.id);
  const isMarked = useSessionStore(
    ({ session }) => session?.onboarded === true,
  );
  const hasChatsHere = useConversationListStore(
    ({ conversations }) => conversations.length > 0,
  );
  // Asked once while the app is open: a later answer must not take them out of their chat.
  const { data: standing } = useQuery({
    queryKey: ["onboarding", "standing", userId],
    queryFn: askStanding,
    enabled: !isMarked && !hasChatsHere,
    staleTime: Number.POSITIVE_INFINITY,
    gcTime: Number.POSITIVE_INFINITY,
  });

  const isKnown = isMarked || hasChatsHere || standing === "known";
  useEffect(() => {
    if (isKnown) void markOnboarded();
  }, [isKnown]);

  if (isKnown) return "chat";
  if (!standing) return "asking";
  return standing === "new" ? "onboarding" : "chat";
}
