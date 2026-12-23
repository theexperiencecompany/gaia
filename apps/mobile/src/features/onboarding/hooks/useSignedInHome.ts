import { useQuery } from "@tanstack/react-query";
import { useEffect } from "react";
import { accountQuery } from "@/features/settings/settings-api";
import { useSessionStore } from "@/lib/session";
import { markOnboarded } from "../mark-onboarded";

/**
 * Where a signed-in person opens: their chat, or onboarding when the server says it is
 * unfinished. Unreachable is not unfinished, so without an answer it is the chat.
 */
export function useSignedInHome(): "asking" | "chat" | "onboarding" {
  const isKnown = useSessionStore(({ session }) => session?.onboarded === true);
  const { data, isPending } = useQuery({
    ...accountQuery,
    enabled: !isKnown,
    retry: false,
  });
  const isDone = data?.onboarding?.completed === true;
  useEffect(() => {
    if (isDone) void markOnboarded();
  }, [isDone]);

  if (isKnown || isDone) return "chat";
  if (isPending) return "asking";
  return data ? "onboarding" : "chat";
}
