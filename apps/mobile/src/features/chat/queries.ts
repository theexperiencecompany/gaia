import { useQuery } from "@tanstack/react-query";
import { chatApi } from "./chat-api";

export const chatKeys = {
  all: ["chat"] as const,
  conversations: () => [...chatKeys.all, "conversations"] as const,
  page: (id: string) => [...chatKeys.all, "page", id] as const,
};

export function useConversationsQuery() {
  return useQuery({
    queryKey: chatKeys.conversations(),
    queryFn: () => chatApi.fetchConversations(),
    staleTime: 15_000,
  });
}
