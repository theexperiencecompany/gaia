import type { PushData } from "@gaia/shared/api/generated";
import { PUSH_ACTION } from "@gaia/shared/notifications/pushActions";
import { act, render } from "@testing-library/react";
import { AppState } from "react-native";
import { beforeEach, describe, expect, it, vi } from "vitest";
import {
  chatPersistence,
  useConversationListStore,
  useLiveConversationStore,
} from "@/features/chat/chat-stores";
import { useDraftStore } from "@/features/chat/draft-store";
import { notePath, updater } from "@/features/updates/self-updater";
import { isHeld } from "@/lib/holds";
import { useSessionStore } from "@/lib/session";
import { NotificationHost } from "./NotificationHost";

const phone = vi.hoisted(() => ({
  tapped: null as unknown,
  isAllowed: false,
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
    getPermissionsAsync: async () => ({
      granted: phone.isAllowed,
      canAskAgain: false,
    }),
    getExpoPushTokenAsync: async () => ({ data: "ExponentPushToken[ada]" }),
    setNotificationCategoryAsync: async () => null,
    getPresentedNotificationsAsync: async () => [],
    unregisterForNotificationsAsync: async () => undefined,
    dismissAllNotificationsAsync: async () => undefined,
    setBadgeCountAsync: async () => true,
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
vi.mock("./OfferSheet", () => ({ OfferSheet: () => "Can I reach you?" }));

const LISBON = "11111111-1111-4111-8111-111111111111";
const LINK = "https://browser.test/step";

const pushTo = (where: Partial<PushData>): PushData => ({
  notification_id: "n1",
  user_id: "ada",
  kind: "chat_reply",
  opens: "chat",
  ...where,
});
const press = (push: PushData, actionIdentifier: string, userText?: string) =>
  act(() =>
    phone.tap({
      actionIdentifier,
      userText,
      notification: { request: { identifier: "p1", content: { data: push } } },
    }),
  );
const tap = (push: PushData) =>
  press(push, "expo.modules.notifications.actions.DEFAULT");
/** The saved sign-in was read. */
const restoreSession = (eraseAfter: string | null = null) =>
  act(async () =>
    useSessionStore.getState().setSession({
      origin: "https://api.test",
      token: "gmd_ada",
      user: { id: "ada", email: "ada@example.test", name: "Ada", eraseAfter },
    }),
  );

const listLisbon = () =>
  useConversationListStore.getState().upsertConversations([
    {
      id: LISBON,
      title: "Lisbon trip",
      isUnread: true,
      awaitingApproval: false,
      createdAt: new Date(),
      updatedAt: new Date(),
    },
  ]);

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
  phone.isAllowed = false;
  useSessionStore.setState({ status: "loading", session: null });
});

it("keeps a tap from an update while the sign-in is read and its chat is fetched", async () => {
  let goOffline: () => void = () => undefined;
  const offline = new Promise<Response>((_, reject) => {
    goOffline = () => reject(new TypeError("Network request failed"));
  });
  vi.stubGlobal("fetch", () => offline);
  listLisbon();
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

it("asks and registers nothing while the account waits to be erased, and both at once when it is restored", async () => {
  phone.isAllowed = true;
  const server = vi.fn<typeof fetch>(
    async () => new Response(null, { status: 204 }),
  );
  vi.stubGlobal("fetch", server);
  const registered = () =>
    server.mock.calls.filter(([url]) =>
      String(url).endsWith("/notifications/register-device"),
    ).length;
  const { container } = render(<NotificationHost />);

  await restoreSession("2027-01-07T09:00:00Z");
  await act(() => new Promise((done) => setTimeout(done, 50)));
  expect(container.textContent).toBe("");
  expect(registered()).toBe(0);

  await restoreSession(null);
  expect(container.textContent).toBe("Can I reach you?");
  await vi.waitFor(() => expect(registered()).toBe(1));
});

describe("Reply on a notification", () => {
  const reply = async () => {
    listLisbon();
    render(<NotificationHost />);
    press(pushTo({ conversation_id: LISBON }), PUSH_ACTION.REPLY, "Yes, book");
    await restoreSession();
  };
  const sentTo = (id: string) =>
    Object.values(
      useLiveConversationStore.getState().conversations[id]?.sends ?? {},
    ).map(({ body }) => body);

  beforeEach(() => {
    vi.restoreAllMocks();
    useLiveConversationStore.getState().discard(LISBON);
    vi.spyOn(console, "warn").mockImplementation(() => undefined);
    vi.stubGlobal("fetch", async () => {
      throw new TypeError("Network request failed");
    });
  });

  it("sends the words alone into its chat, also when the chat cannot be marked read", async () => {
    await reply();
    await vi.waitFor(() =>
      expect(sentTo(LISBON)).toEqual([
        expect.objectContaining({
          text: "Yes, book",
          reply_to: null,
          file_ids: [],
          selected_tool: null,
        }),
      ]),
    );
    expect(useDraftStore.getState().drafts).toEqual({});
  });

  it("keeps the words in the message box of a new chat when its chat cannot be restored", async () => {
    vi.spyOn(chatPersistence, "restore").mockRejectedValue(
      new Error("disk I/O error"),
    );
    await reply();
    await vi.waitFor(() =>
      expect(useDraftStore.getState().drafts).toEqual({ "": "Yes, book" }),
    );
    expect(useConversationListStore.getState().activeConversationId).toBeNull();
    expect(sentTo(LISBON)).toEqual([]);
  });
});
