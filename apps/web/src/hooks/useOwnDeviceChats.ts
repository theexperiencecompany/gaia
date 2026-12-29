import { useEffect } from "react";
import { useCurrentUser } from "@/features/auth/hooks/useCurrentUser";

/** The account the chats saved in this browser belong to. */
const CHATS_OWNER_KEY = "gaia_chats_owner";

async function claimDeviceChats(userId: string): Promise<void> {
  const owner = localStorage.getItem(CHATS_OWNER_KEY);
  if (owner === userId) return;
  if (owner !== null) {
    const { db } = await import("@/lib/db/chatDb");
    await db.clearAll();
  }
  // Only once they are gone, so a clear cut short is tried again on the next load.
  localStorage.setItem(CHATS_OWNER_KEY, userId);
  if (owner === null) return;
  // The list sync may have stored this account's chats before the clear.
  const { batchSyncConversations } = await import("@/services/syncService");
  await batchSyncConversations({ background: true });
}

/**
 * Clear the chats another account left in this browser once somebody else signs in. They stay
 * until then, so an unsent message survives its own account's session running out.
 */
export const useOwnDeviceChats = (): void => {
  const userId = useCurrentUser()?.user_id;
  useEffect(() => {
    if (!userId) return;
    claimDeviceChats(userId).catch((error: unknown) =>
      console.error("Clearing another account's chats failed:", error),
    );
  }, [userId]);
};
