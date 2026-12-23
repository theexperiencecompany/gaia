import { useQuery } from "@tanstack/react-query";
import { useEffect } from "react";
import { hasChatsQuery } from "@/features/chat/chat-api";
import { accountQuery } from "@/features/settings/settings-api";
import { useSessionStore } from "@/lib/session";
import { markOnboarded } from "../mark-onboarded";

/**
 * Where a signed-in person opens. Onboarding is only for someone new: the server says it is
 * unfinished and the account has no chats. Anyone who has used GAIA goes to their chat, and
 * so does anyone the server cannot be asked about.
 */
export function useSignedInHome(): "asking" | "chat" | "onboarding" {
  const isKnown = useSessionStore(({ session }) => session?.onboarded === true);
  const account = useQuery({
    ...accountQuery,
    enabled: !isKnown,
    retry: false,
  });
  const isUnfinished = account.data?.onboarding.completed === false;
  const chats = useQuery({
    ...hasChatsQuery,
    enabled: !isKnown && isUnfinished,
    retry: false,
  });

  const isPastIt =
    account.data?.onboarding.completed === true || chats.data === true;
  useEffect(() => {
    if (isPastIt) void markOnboarded();
  }, [isPastIt]);

  if (isKnown || isPastIt) return "chat";
  if (account.isPending || (isUnfinished && chats.isPending)) return "asking";
  return chats.data === false ? "onboarding" : "chat";
}
