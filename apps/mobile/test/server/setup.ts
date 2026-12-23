import { createElement, useEffect } from "react";
import { vi } from "vitest";
import { phoneModules } from "./phone";
import { useRoute } from "./router";

const { go } = useRoute.getState();
const router = { replace: go, push: go, back: () => undefined };

vi.mock("expo-secure-store", () => phoneModules.secureStore);
vi.mock("expo-sqlite/kv-store", () => phoneModules.keyValueStore);
vi.mock("expo-sqlite", () => phoneModules.sqlite);
vi.mock("expo-router", () => ({
  useRouter: () => router,
  Redirect: ({ href }: { href: string }) => {
    useEffect(() => go(href), [href]);
    return null;
  },
}));
vi.mock("expo-file-system", () => ({ File: class {} }));
vi.mock("expo-linking", () => ({}));
vi.mock("expo-web-browser", () => ({
  maybeCompleteAuthSession: () => undefined,
}));
vi.mock("expo-constants", () => ({ default: { deviceName: "Test phone" } }));
vi.mock("expo-crypto", () => ({ randomUUID: () => crypto.randomUUID() }));
vi.mock("react-native-sse", () => ({ default: class {} }));
vi.mock("@/components/BootScreen", () => ({ BootScreen: () => null }));
// The chat has its own tests; here it only matters that it opened, and on which chat.
vi.mock("@/features/chat/components/ChatScreen", async () => {
  const { useConversationListStore } = await import(
    "@/features/chat/chat-stores"
  );
  return {
    ChatScreen: () =>
      createElement("div", {
        "data-testid": "chat-screen",
        "data-conversation": useConversationListStore(
          (state) => state.activeConversationId,
        ),
      }),
  };
});
