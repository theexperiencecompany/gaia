import { createSelfUpdater, mayReload } from "@gaia/shared/app-updates";
import { DISPLAY_STATE, sendingLoadingRow } from "@gaia/shared/conversation";
import { usePathname } from "expo-router";
import * as Updates from "expo-updates";
import { useEffect } from "react";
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
const IS_ON = !__DEV__ && Updates.isEnabled;
/** How often a downloaded version asks whether it may run. */
const ASK_EVERY_MS = 1000;
/** Where a reload lands, signed in and signed out. */
const START_SCREENS = new Set(["/", "/login"]);

let pathname = "";
let isUntouched = true;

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

const updater = createSelfUpdater({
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

/** Moves the app to a newly published version by itself, at a moment nobody loses anything. */
export function SelfUpdate() {
  const path = usePathname();
  const { isUpdatePending, downloadedUpdate } = Updates.useUpdates();
  // A rollback to the built-in version has no id, only its date.
  const version =
    isUpdatePending && downloadedUpdate
      ? (downloadedUpdate.updateId ?? downloadedUpdate.createdAt.toISOString())
      : null;

  useEffect(() => {
    pathname = path;
  }, [path]);

  useEffect(() => {
    if (!IS_ON) return;
    void updater.look();
    let wasAway = false;
    const subscription = AppState.addEventListener("change", (state) => {
      if (state === "background") wasAway = true;
      // Back from Face ID or a system sheet is not back from elsewhere.
      if (state !== "active" || !wasAway) return;
      wasAway = false;
      isUntouched = true;
      void updater.look();
    });
    return () => subscription.remove();
  }, []);

  useEffect(() => {
    if (!IS_ON || !version) return;
    const ask = () => updater.apply(version);
    ask();
    const timer = setInterval(ask, ASK_EVERY_MS);
    const subscription = AppState.addEventListener("change", ask);
    return () => {
      clearInterval(timer);
      subscription.remove();
    };
  }, [version]);

  return null;
}
