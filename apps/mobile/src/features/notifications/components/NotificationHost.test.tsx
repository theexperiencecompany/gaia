import type { PushData } from "@gaia/shared/api/generated";
import { act, render } from "@testing-library/react";
import { AppState } from "react-native";
import { beforeEach, expect, it, vi } from "vitest";
import { useConversationListStore } from "@/features/chat/chat-stores";
import { notePath, updater } from "@/features/updates/self-updater";
import { isHeld } from "@/lib/holds";
import { useSessionStore } from "@/lib/session";
import { NotificationHost } from "./NotificationHost";

const phone = vi.hoisted(() => ({
  tapped: null as unknown,
  listeners: new Set<() => void>(),
  restart: vi.fn(async () => undefined),
  browse: vi.fn<(link: string) => Promise<void>>(),
  tap(response: unknown) {
    phone.tapped = response;
    for (const listener of phone.listeners) listener();
  },
}));
vi.mock("expo-updates", () => ({
  isEnabled: true,
  checkForUpdateAsync: async () => ({ isAvailable: false }),
  fetchUpdateAsync: async () => undefined,
  reloadAsync: phone.restart,
}));
vi.mock("expo-notifications", async () => {
  const { useSyncExternalStore } = await import("react");
  return {
    AndroidImportance: {},
    AndroidNotificationVisibility: {},
    setNotificationHandler: () => undefined,
    getPermissionsAsync: async () => ({ granted: false, canAskAgain: false }),
    clearLastNotificationResponse: () => phone.tap(null),
    useLastNotificationResponse: () =>
      useSyncExternalStore(
        (listener) => {
          phone.listeners.add(listener);
          return () => phone.listeners.delete(listener);
        },
        () => phone.tapped,
      ),
  };
});
vi.mock("expo-web-browser", () => ({
  maybeCompleteAuthSession: () => undefined,
  openBrowserAsync: phone.browse,
}));
vi.mock("./OfferSheet", () => ({ OfferSheet: () => null }));

const LISBON = "11111111-1111-4111-8111-111111111111";
const LINK = "https://browser.test/step";

const pushTo = (where: Partial<PushData>): PushData => ({
  notification_id: "n1",
  user_id: "ada",
  kind: "chat_reply",
  opens: "chat",
  ...where,
});
const tap = (push: PushData) =>
  act(() =>
    phone.tap({
      actionIdentifier: "expo.modules.notifications.actions.DEFAULT",
      notification: { request: { identifier: "p1", content: { data: push } } },
    }),
  );
/** The saved sign-in was read. */
const restoreSession = () =>
  act(async () =>
    useSessionStore.getState().setSession({
      origin: "https://api.test",
      token: "gmd_ada",
      user: { id: "ada", email: "ada@example.test", name: "Ada" },
    }),
  );

let version = 0;
/** Whether a newly downloaded version takes over, as it asks to every second. */
function restartsForUpdate(): boolean {
  phone.restart.mockClear();
  version += 1;
  updater.apply(`version-${version}`);
  return phone.restart.mock.calls.length > 0;
}

beforeEach(() => {
  // Behind another app nothing but unfinished work keeps a new version waiting.
  Object.assign(AppState, { currentState: "background" });
  notePath("/");
  useSessionStore.setState({ status: "loading", session: null });
});

it("keeps a tap from an update while the sign-in is read and its chat is fetched", async () => {
  let goOffline: () => void = () => undefined;
  const offline = new Promise<Response>((_, reject) => {
    goOffline = () => reject(new TypeError("Network request failed"));
  });
  vi.stubGlobal("fetch", () => offline);
  useConversationListStore.getState().upsertConversations([
    {
      id: LISBON,
      title: "Lisbon trip",
      awaitingApproval: false,
      createdAt: new Date(),
      updatedAt: new Date(),
    },
  ]);
  render(<NotificationHost />);

  tap(pushTo({ conversation_id: LISBON }));
  expect(restartsForUpdate()).toBe(false);
  // The tap holds by itself, not only because a sign-in is being read.
  expect(isHeld()).toBe(true);

  await restoreSession();
  expect(phone.tapped).toBeNull();
  expect(restartsForUpdate()).toBe(false);

  await act(async () => goOffline());
  await vi.waitFor(() => expect(restartsForUpdate()).toBe(true));
  expect(useConversationListStore.getState().activeConversationId).toBe(LISBON);
});

it("does not restart under the page a tap opened until it is closed", async () => {
  let close: () => void = () => undefined;
  phone.browse.mockReturnValue(
    new Promise((resolve) => {
      close = resolve;
    }),
  );
  render(<NotificationHost />);

  tap(pushTo({ opens: "browser", link: LINK }));
  await restoreSession();
  expect(phone.browse).toHaveBeenCalledExactlyOnceWith(LINK);
  expect(restartsForUpdate()).toBe(false);

  await act(async () => close());
  expect(restartsForUpdate()).toBe(true);
});
