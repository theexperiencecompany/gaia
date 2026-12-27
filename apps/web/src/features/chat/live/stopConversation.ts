import { chatApi } from "@/features/chat/api/chatApi";
import { toast } from "@/lib/toast";

/** Stops everything a conversation runs; what was shown stays, marked stopped by the server. False when it could not be. */
export async function stopConversation(
  conversationId: string,
): Promise<boolean> {
  try {
    await chatApi.stopConversation(conversationId);
    return true;
  } catch (error) {
    console.error("[stopConversation] stop failed:", error);
    toast.error("Couldn't stop GAIA. Try again.");
    return false;
  }
}
