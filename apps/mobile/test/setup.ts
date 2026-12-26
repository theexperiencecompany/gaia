import { cleanup } from "@testing-library/react";
import { createContext, createElement, useEffect } from "react";
import { afterEach, vi } from "vitest";
import { phoneModules } from "./phone";
import { screenOptions, useParams, useRoute } from "./router";
import { keyboard } from "./stubs/keyboard";

const { go } = useRoute.getState();
type Href = string | { pathname: string; params: Record<string, string> };
const open = (href: Href) =>
  go(
    typeof href === "string"
      ? href
      : `${href.pathname}?${new URLSearchParams(href.params)}`,
  );
const router = {
  replace: open,
  push: open,
  dismissTo: open,
  setParams: (params: Record<string, string | undefined>) =>
    useParams.setState(params),
  back: () => undefined,
};

// React Native measures rows against the thread; here every row is somewhere, 100 tall.
Object.assign(HTMLElement.prototype, {
  measureLayout: (
    _relativeTo: unknown,
    onSuccess: (x: number, y: number, width: number, height: number) => void,
  ) => onSuccess(0, 0, 390, 100),
  scrollTo: () => undefined,
  isFocused(this: HTMLElement) {
    return document.activeElement === this;
  },
});
afterEach(() => {
  cleanup();
  Object.assign(keyboard, { comesWhenAsked: false, isUp: false });
});

vi.mock("react-native-worklets", () => ({
  scheduleOnUI: () => undefined,
  scheduleOnRN: (run: () => void) => run(),
}));
vi.mock("react-native-keyboard-controller", () => ({
  useKeyboardHandler: () => undefined,
}));
vi.mock("react-native-safe-area-context", () => ({
  SafeAreaView: ({ children }: { children: unknown }) => children,
  useSafeAreaInsets: () => ({ top: 59, bottom: 34, left: 0, right: 0 }),
  useSafeAreaFrame: () => ({ x: 0, y: 0, width: 390, height: 844 }),
}));
vi.mock("react-native-gesture-handler", () => {
  const pan: object = new Proxy({}, { get: () => () => pan });
  return {
    Gesture: { Pan: () => pan },
    GestureDetector: ({ children }: { children: unknown }) => children,
  };
});
vi.mock("react-native-drawer-layout", () => ({
  DrawerGestureContext: createContext(undefined),
}));
vi.mock("react-native-svg", () => {
  const nothing = () => null;
  return {
    default: nothing,
    Circle: nothing,
    G: nothing,
    Line: nothing,
    Path: nothing,
    Rect: nothing,
    Text: nothing,
  };
});
vi.mock("sonner-native", () => ({
  toast: { error: () => undefined, success: () => undefined },
}));
vi.mock("expo-linear-gradient", () => ({ LinearGradient: () => null }));
vi.mock("expo-image", () => ({ Image: () => null }));
vi.mock("expo-status-bar", () => ({ StatusBar: () => null }));
vi.mock("uniwind", () => ({
  Uniwind: {
    currentTheme: "dark",
    setTheme: () => undefined,
    getCSSVariable: () => "#fff",
  },
  useUniwind: () => ({ theme: "dark" }),
  useCSSVariable: (name: string | string[]) =>
    Array.isArray(name) ? name.map(() => "#fff") : "#fff",
  useResolveClassNames: () => ({ color: "#fff", width: 16, height: 16 }),
  withUniwind: <T>(component: T) => component,
  ScopedTheme: ({ children }: { children: unknown }) => children,
}));
vi.mock("@/ui/glass-support", () => ({
  liquidGlassAvailable: true,
  withGlass: (isShown: boolean) => (isShown ? 1 : 0),
}));
vi.mock("@/ui/glass", () => ({
  GlassSurface: ({ children }: { children: unknown }) => children,
}));
vi.mock("@/ui/SystemMenu", () => ({ SystemMenu: () => null }));
vi.mock("@/ui/haptics", () => ({
  haptics: new Proxy({}, { get: () => () => undefined }),
}));
vi.mock("@/components/ui/markdown-renderer", () => ({
  MarkdownRenderer: ({ content }: { content: string }) => content,
}));
// Files, tools and reactions come with it, and none of them is part of an answer.
vi.mock("@/features/chat/components/chat/UserBubble", () => ({
  UserBubble: ({ text }: { text: string }) => text,
}));
vi.mock("expo-secure-store", () => phoneModules.secureStore);
vi.mock("expo-sqlite/kv-store", () => phoneModules.keyValueStore);
vi.mock("expo-sqlite", () => phoneModules.sqlite);
vi.mock("expo-router", () => ({
  Stack: {
    Screen: ({ options }: { options: object }) => {
      screenOptions.now = options;
      return null;
    },
  },
  router,
  useIsFocused: () => true,
  useRouter: () => router,
  useLocalSearchParams: () => useParams(),
  Redirect: ({ href }: { href: string }) => {
    useEffect(() => go(href), [href]);
    return null;
  },
}));
// Notifications are on already, so nothing here is asked.
vi.mock("expo-notifications", () => ({
  AndroidImportance: {},
  AndroidNotificationVisibility: {},
  setNotificationHandler: () => undefined,
  getPermissionsAsync: async () => ({ granted: true, canAskAgain: false }),
}));
vi.mock("expo-file-system", () => ({ File: class {} }));
vi.mock("expo-linking", () => ({}));
vi.mock("expo-web-browser", () => ({
  maybeCompleteAuthSession: () => undefined,
}));
vi.mock("expo-constants", () => ({ default: { deviceName: "Test phone" } }));
vi.mock("expo-crypto", () => ({ randomUUID: () => crypto.randomUUID() }));
vi.mock("sonner-native", () => ({
  toast: Object.assign(() => undefined, { error: () => undefined }),
}));
// The animation is native; here GAIA is a name, and what it does is tested by its actor.
vi.mock("@/features/mascot/components/Mascot", () => ({
  Mascot: ({ label }: { label: string }) => label,
}));
vi.mock("@/features/mascot/lib/art", () => ({ artSource: () => 1 }));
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
