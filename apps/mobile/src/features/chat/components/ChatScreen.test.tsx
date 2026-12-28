import { SUBSCRIPTION_REQUIRED_CODE } from "@gaia/shared/types/subscription";
import { QueryClientProvider } from "@tanstack/react-query";
import {
  act,
  cleanup,
  fireEvent,
  render,
  renderHook,
  screen,
  waitFor,
} from "@testing-library/react";
import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import type { Session } from "@/lib/session";
import { eraseDatabases, keychain } from "../../../../test/phone";

vi.unmock("@/features/chat/components/ChatScreen");
// The native card kit, and GAIA itself: neither has a part in what is written or loaded.
vi.mock("@gaia/shared/cards/sendDecision", () => ({
  sendDecision: () => undefined,
}));
vi.mock("@/features/chat/gaia/ChatGaia", () => ({ ChatGaia: () => null }));
vi.mock("./chat/ChatDrawer", () => ({
  ChatDrawer: ({ children }: { children: unknown }) => children,
}));
vi.mock("./chat/ChatSidebar", () => ({ ChatSidebar: () => null }));
vi.mock("./chat/ChatHeader", () => ({
  ChatHeader: ({ onNewChat }: { onNewChat: () => void }) => (
    <button type="button" aria-label="New chat" onClick={onNewChat} />
  ),
}));
vi.mock("./chat/ChatThread", () => ({
  ChatThread: ({
    rows,
    emptyMode,
    draft,
    onChangeDraft,
    onSend,
    onReload,
  }: {
    rows: unknown[];
    emptyMode: string;
    draft: string;
    onChangeDraft: (text: string) => void;
    onSend: () => void;
    onReload: () => void;
  }) => (
    <>
      <p
        data-testid="thread"
        title={rows.length > 0 ? "messages" : emptyMode}
      />
      <input
        aria-label="Message GAIA"
        value={draft}
        onChange={({ target }) => onChangeDraft(target.value)}
      />
      <button type="button" aria-label="Send" onClick={onSend} />
      <button type="button" aria-label="Try again" onClick={onReload} />
    </>
  ),
}));

const ADA: Session = {
  origin: "https://api.test",
  token: "gmd_ada",
  user: { id: "ada", email: "ada@example.test", name: "Ada" },
};
const BEN: Session = {
  origin: "https://api.test",
  token: "gmd_ben",
  user: { id: "ben", email: "ben@example.test", name: "Ben" },
};
const LISBON = "11111111-1111-4111-8111-111111111111";
const DENTIST = "22222222-2222-4222-8222-222222222222";

const answer = vi.fn<typeof fetch>();

/** Opens the app as iOS does: with nothing in memory, only what the phone kept. */
async function openApp(session: Session = ADA) {
  cleanup();
  vi.resetModules();
  const { ChatScreen } = await import("./ChatScreen");
  const { queryClient } = await import("@/lib/query-client");
  const { useSessionStore } = await import("@/lib/session");
  const { conversationActions } = await import("../conversation-sync");
  const { sendMessage } = await import("../live-store");
  const { signOut } = await import("@/features/auth/auth-store");
  const { chatDb } = await import("../chat-db");
  const { useConversationListStore } = await import("../chat-stores");
  const { useDraftStore } = await import("../draft-store");
  useSessionStore.getState().setSession(session);
  render(
    <QueryClientProvider client={queryClient}>
      <ChatScreen />
    </QueryClientProvider>,
  );
  return {
    chatDb,
    sendMessage,
    append: (text: string) => act(() => useDraftStore.getState().append(text)),
    open: (id: string | null) => act(() => conversationActions.open(id)),
    remove: (id: string) => act(() => conversationActions.remove(id)),
    list: (id: string) =>
      act(() =>
        useConversationListStore.getState().upsertConversations([
          {
            id,
            title: "Lisbon trip",
            awaitingApproval: false,
            createdAt: new Date(),
            updatedAt: new Date(),
          },
        ]),
      ),
    signOut: () => act(signOut),
    signIn: (next: Session) =>
      act(() => useSessionStore.getState().setSession(next)),
  };
}

const box = () => screen.getByLabelText<HTMLInputElement>("Message GAIA");
const type = (value: string) => fireEvent.change(box(), { target: { value } });
const press = (name: string) => fireEvent.click(screen.getByLabelText(name));
/** The phone's own copy, whoever may read it. */
async function savedDrafts() {
  const { openDatabaseSync } = await import("expo-sqlite");
  return openDatabaseSync("chats.db").getAllSync("SELECT text FROM drafts");
}
/** Long enough for what was typed to be written to the phone. */
const settle = () => act(() => new Promise((done) => setTimeout(done, 20)));

// The first load compiles the whole chat, which is no part of what a test waits for.
beforeAll(() => import("./ChatScreen"), 120_000);
beforeEach(() => {
  eraseDatabases();
  keychain.clear();
  answer.mockReset().mockRejectedValue(new TypeError("Network request failed"));
  vi.stubGlobal("fetch", answer);
});

describe("a message being written", () => {
  it("is still there when the app restarts right after the last letter", async () => {
    await openApp();
    type("Book the dentist");
    await openApp();
    expect(box().value).toBe("Book the dentist");
  });

  it("is there in the chat an update reopens, so only what is not saved holds the update back", async () => {
    const app = await openApp();
    await app.open(LISBON);
    type("On my way");
    const { hasUnsavedDraft, useDraftStore } = await import("../draft-store");
    expect(hasUnsavedDraft()).toBe(false);
    act(() =>
      useDraftStore.getState().setTool({ name: "web_search", category: "web" }),
    );
    expect(hasUnsavedDraft()).toBe(true);

    const { keepChatOpen } = await import("@/lib/kept-over-reload");
    keepChatOpen(LISBON);
    await openApp();
    expect(box().value).toBe("On my way");
  });

  it("holds an update back while the phone has no copy of it, until it is saved or cleared", async () => {
    const app = await openApp();
    const { hasUnsavedDraft } = await import("../draft-store");
    const log = vi.spyOn(console, "error").mockReturnValue();
    const save = vi.spyOn(app.chatDb, "saveDraft");
    const fail = () => {
      throw new Error("database or disk is full");
    };

    save.mockImplementationOnce(fail);
    type("On my way");
    expect(hasUnsavedDraft()).toBe(true);
    await app.open(LISBON);
    type("Is Thursday free?");
    expect(hasUnsavedDraft()).toBe(true);
    await app.open(null);
    type("On my way!");
    expect(hasUnsavedDraft()).toBe(false);

    save.mockImplementation(fail);
    type("On my way now");
    expect(hasUnsavedDraft()).toBe(true);
    type("");
    expect(hasUnsavedDraft()).toBe(false);
    type("For Ada only");
    await app.signIn(BEN);
    expect(hasUnsavedDraft()).toBe(false);
    save.mockRestore();
    log.mockRestore();
  });

  it("belongs to its chat, and a new chat has its own", async () => {
    const app = await openApp();
    type("Something new");
    await app.open(LISBON);
    expect(box().value).toBe("");
    type("On my way");
    await app.open(DENTIST);
    type("Is Thursday free?");
    await settle();

    const later = await openApp();
    expect(box().value).toBe("Something new");
    await later.open(LISBON);
    expect(box().value).toBe("On my way");
    await later.open(DENTIST);
    expect(box().value).toBe("Is Thursday free?");
    press("New chat");
    expect(box().value).toBe("Something new");
  });

  it("is gone once it was sent", async () => {
    const app = await openApp();
    await app.open(LISBON);
    type("On my way");
    await settle();
    press("Send");
    expect(box().value).toBe("");
    await settle();
    const later = await openApp();
    await later.open(LISBON);
    expect(box().value).toBe("");
  });

  it("keeps a reply given back to a new chat, after what was there already", async () => {
    const app = await openApp();
    type("Something new");
    await app.append("On my way");
    await settle();
    await openApp();
    expect(box().value).toBe("Something new On my way");
  });

  it("is gone when they sign out, for the next person and for them", async () => {
    const app = await openApp();
    type("For Ada only");
    await settle();
    await app.signOut();
    await app.signIn(BEN);
    expect(box().value).toBe("");
    await settle();
    await openApp(BEN);
    expect(box().value).toBe("");
    await openApp(ADA);
    expect(box().value).toBe("");
    expect(await savedDrafts()).toEqual([]);
  });

  it("is not shown to someone who signed in while an older version, which cannot delete it, ran", async () => {
    await openApp();
    type("For Ada only");
    await settle();
    const { openDatabaseSync } = await import("expo-sqlite");
    openDatabaseSync("chats.db").execSync(
      "UPDATE clears SET count = count + 1; DELETE FROM conversations; DELETE FROM screens;",
    );
    await openApp(BEN);
    expect(box().value).toBe("");
  });

  it("goes with its chat, once the server has deleted it", async () => {
    const app = await openApp();
    await app.open(LISBON);
    type("On my way");
    answer.mockResolvedValue(new Response(null, { status: 204 }));
    await app.remove(LISBON);
    expect(await savedDrafts()).toEqual([]);
    await app.open(LISBON);
    expect(box().value).toBe("");
  });

  it("stays when its chat could not be deleted", async () => {
    const app = await openApp();
    await app.list(LISBON);
    await app.open(LISBON);
    type("On my way");
    await expect(app.remove(LISBON)).rejects.toThrow();
    await settle();
    const later = await openApp();
    await later.open(LISBON);
    expect(box().value).toBe("On my way");
  });
});

describe("a temporary chat", () => {
  /** The bodies of the messages sent, in order, and the chats the server was told to delete. */
  function server(status = 202) {
    const sent: { temporary?: string }[] = [];
    const deleted: string[] = [];
    answer.mockImplementation(async (url, request) => {
      if (request?.method === "DELETE") {
        deleted.push(String(url).split("/").at(-1) ?? "");
        return Response.json({});
      }
      if (request?.method !== "POST" || !String(url).endsWith("/messages"))
        throw new TypeError("offline");
      sent.push(JSON.parse(String(request.body)));
      return Response.json(
        status === 202
          ? {}
          : { message: "no", code: SUBSCRIPTION_REQUIRED_CODE },
        { status },
      );
    });
    return { sent, deleted };
  }

  async function choose() {
    const { temporaryChats, useTemporaryChatStore } = await import(
      "../chat-stores"
    );
    act(temporaryChats.choose);
    return () => useTemporaryChatStore.getState();
  }

  /** Everything the phone's own database holds of chats, as text. */
  async function saved() {
    const { openDatabaseSync } = await import("expo-sqlite");
    const db = openDatabaseSync("chats.db");
    return JSON.stringify(
      ["conversations", "screens", "drafts"].map((table) =>
        db.getAllSync(`SELECT * FROM ${table}`),
      ),
    );
  }

  it("leaves nothing on the phone, even words written before it was chosen", async () => {
    const { sent, deleted } = server();
    await openApp();
    type("walrus");
    expect(await saved()).toContain("walrus");
    const state = await choose();
    expect(await saved()).not.toContain("walrus");

    type("walrus one");
    press("Send");
    await settle();
    type("walrus two");
    press("Send");
    await settle();
    expect(sent.map(({ temporary }) => temporary)).toEqual([
      "without_memory",
      "continue",
    ]);
    type("walrus three");
    await new Promise((done) => setTimeout(done, 500));
    expect(await saved()).not.toContain("walrus");

    const id = state().chat?.id;
    press("New chat");
    await settle();
    expect(deleted).toEqual([id]);
    expect(state()).toEqual({ next: null, chat: null });
    expect(await saved()).not.toContain("walrus");
  });

  it("ends when another chat is opened", async () => {
    const { deleted } = server();
    const app = await openApp();
    const state = await choose();
    type("hello");
    press("Send");
    await settle();
    const id = state().chat?.id;
    await app.open(LISBON);
    expect(deleted).toEqual([id]);
  });

  it("is still a temporary chat after its first message was refused", async () => {
    server(402);
    await openApp();
    const state = await choose();
    type("walrus");
    press("Send");
    await settle();
    expect(box().value).toBe("walrus");
    expect(state()).toEqual({ next: "without_memory", chat: null });
    expect(await saved()).not.toContain("walrus");
  });
});

describe("a message GAIA refused because its sender has no Pro", () => {
  /** Every message is refused once the returned call is made; nothing else is answered. */
  function refuseLater() {
    let refuse: () => void = () => undefined;
    const asked = new Promise<void>((resolve) => {
      refuse = resolve;
    });
    answer.mockImplementation(async (_url, request) => {
      if (request?.method !== "POST") throw new TypeError("offline");
      await asked;
      return Response.json(
        { message: "GAIA Pro is needed", code: SUBSCRIPTION_REQUIRED_CODE },
        { status: 402 },
      );
    });
    return async () => {
      refuse();
      await settle();
    };
  }

  it("is back in its box, and still there after a restart", async () => {
    const refuse = refuseLater();
    const app = await openApp();
    await app.open(LISBON);
    type("On my way");
    press("Send");
    expect(box().value).toBe("");
    await refuse();
    expect(box().value).toBe("On my way");

    const later = await openApp();
    await later.open(LISBON);
    expect(box().value).toBe("On my way");
  });

  it("goes back to the chat it was sent in when another one is open", async () => {
    const refuse = refuseLater();
    const app = await openApp();
    await app.open(LISBON);
    type("On my way");
    press("Send");
    await app.open(DENTIST);
    type("Is Thursday free?");
    await refuse();
    expect(box().value).toBe("Is Thursday free?");
    await app.open(LISBON);
    expect(box().value).toBe("On my way");
  });

  it("goes back to a new chat when it was the first, before what was typed since", async () => {
    const refuse = refuseLater();
    await openApp();
    type("Plan my week");
    press("Send");
    await settle();
    type("Start with Monday");
    await refuse();
    // The box here holds one line, so read what the phone kept.
    expect(await savedDrafts()).toEqual([
      { text: "Plan my week\nStart with Monday" },
    ]);
  });

  it("comes back in the order it was sent, before what was not sent yet", async () => {
    const refuse = refuseLater();
    const app = await openApp();
    await app.open(LISBON);
    for (const words of ["First", "Second"]) {
      type(words);
      press("Send");
    }
    type("Third");
    await refuse();
    expect(await savedDrafts()).toEqual([{ text: "First\nSecond\nThird" }]);
  });

  it("comes back to a new chat with the one sent right after it", async () => {
    const refuse = refuseLater();
    await openApp();
    for (const words of ["Plan my week", "Start with Monday"]) {
      type(words);
      press("Send");
      await settle();
    }
    await refuse();
    expect(screen.getByTestId("thread").title).toBe("new");
    expect(await savedDrafts()).toEqual([
      { text: "Plan my week\nStart with Monday" },
    ]);
  });

  it("brings its file and tool back to its own chat, and leaves the open one's alone", async () => {
    const refuse = refuseLater();
    const app = await openApp();
    const { useDraftStore, useWritten } = await import("../draft-store");
    const written = renderHook(useWritten).result;
    const choose = (name: string) =>
      act(() => {
        const { setTool, addAttachment } = useDraftStore.getState();
        setTool({ name, category: "web" });
        addAttachment({
          key: `${name}.pdf`,
          name: `${name}.pdf`,
          mimeType: "application/pdf",
          previewUri: null,
          uploaded: null,
        });
      });
    const chosen = () => [
      written.current.tool?.name,
      ...written.current.attachments.map(({ name }) => name),
    ];
    await app.open(LISBON);
    choose("flights");
    type("Book this");
    press("Send");
    await app.open(DENTIST);
    choose("calendar");
    await refuse();
    expect(chosen()).toEqual(["calendar", "calendar.pdf"]);
    await app.open(LISBON);
    expect(chosen()).toEqual(["flights", "flights.pdf"]);
  });

  it.each([
    ["comes back answering the same message", LISBON, "m1"],
    ["does not answer it in another chat", DENTIST, undefined],
  ])("%s", async (_, openNow, answered) => {
    const refuse = refuseLater();
    const app = await openApp();
    await app.open(LISBON);
    const { useDraftStore, useWritten } = await import("../draft-store");
    const written = renderHook(useWritten).result;
    const quoted = { id: "m1", content: "When?", role: "assistant" as const };
    act(() => useDraftStore.getState().setReplyTo(quoted));
    type("At noon");
    press("Send");
    await app.open(openNow);
    await refuse();
    expect(written.current.replyTo?.id).toBe(answered);
  });
});

describe("a chat whose messages are not here yet", () => {
  const thread = () => screen.getByTestId("thread").title;

  it("is not taken for a new one while it loads", async () => {
    answer.mockReturnValue(new Promise(() => undefined));
    const app = await openApp();
    expect(thread()).toBe("new");
    await app.open(LISBON);
    expect(thread()).toBe("loading");
  });

  it("says so when it could not load, and loads when asked again", async () => {
    const app = await openApp();
    await app.open(LISBON);
    await waitFor(() => expect(thread()).toBe("failed"));
    answer.mockReturnValue(new Promise(() => undefined));
    press("Try again");
    await waitFor(() => expect(thread()).toBe("loading"));
  });
});
