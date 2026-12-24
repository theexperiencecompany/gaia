import { createSelfUpdater, mayReload } from "@gaia/shared/app-updates";
import { DISPLAY_STATE, sendingLoadingRow } from "@gaia/shared/conversation";
import * as Updates from "expo-updates";
import { AppState } from "react-native";
import { providerSignInUnderWay } from "@/features/auth/auth-store";
import {
  useConversationListStore,
  useLiveConversationStore,
} from "@/features/chat/chat-stores";
import { useDraftStore } from "@/features/chat/draft-store";
import { isHeld } from "@/lib/holds";
import { keepChatOpen, lastReload } from "@/lib/kept-over-reload";
import { useSessionStore } from "@/lib/session";

/** A development build runs what this computer serves; there is nothing to look for. */
export const IS_ON = !__DEV__ && Updates.isEnabled;
/** Where a reload lands, signed in and signed out. */
const START_SCREENS = new Set(["/", "/login"]);

let pathname = "";
let isUntouched = true;

export function notePath(path: string): void {
  pathname = path;
}

/** The app was opened or came back: until a touch, a restart interrupts nothing. */
export function noteArrival(): void {
  isUntouched = true;
}

/** For the root view, which hears of every touch first: someone started using the app. Never takes the touch. */
export function noteTouch(): boolean {
  isUntouched = false;
  return false;
}

const openChat = () => useConversationListStore.getState().activeConversationId;

/** Whether the open chat is sending or being answered; one waiting for approval waits as well after a reload. */
function isReplying(): boolean {
  const live = useLiveConversationStore.getState().conversations;
  const chat = live[openChat() ?? ""];
  if (!chat) return false;
  const { visible, status } = sendingLoadingRow(chat.view, chat.sends);
  return visible && status !== DISPLAY_STATE.AWAITING_APPROVAL;
}

function hasDraft(): boolean {
  const { draft, attachments, tool, replyTo } = useDraftStore.getState();
  return Boolean(draft.trim() || attachments.length > 0 || tool || replyTo);
}

export const updater = createSelfUpdater({
  // expo-updates answers no for a version that crashed on this phone before.
  check: async () => {
    const { isAvailable, isRollBackToEmbedded } =
      await Updates.checkForUpdateAsync();
    return isAvailable || isRollBackToEmbedded;
  },
  fetch: Updates.fetchUpdateAsync,
  reload: async () => {
    keepChatOpen(openChat());
    try {
      await Updates.reloadAsync();
    } catch (error) {
      keepChatOpen(null);
      throw error;
    }
  },
  mayReload: () =>
    mayReload({
      appState: AppState.currentState,
      isUntouched,
      isAtStart: START_SCREENS.has(pathname),
      hasOpenChat: openChat() !== null,
      isRestoring: useSessionStore.getState().status === "loading",
      isSigningIn: providerSignInUnderWay() !== null,
      hasDraft: hasDraft(),
      isReplying: isReplying(),
      isHeld: isHeld(),
    }),
  lastReload,
  now: Date.now,
  onError: (what, error) => console.warn(`[updates] ${what}:`, error),
});
