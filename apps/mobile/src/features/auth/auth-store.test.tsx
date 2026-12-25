import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { eraseDatabases, keychain, phoneModules } from "../../../test/phone";

const ORIGIN = "https://api.test";
const LISBON = "11111111-1111-4111-8111-111111111111";

const answer = vi.fn<typeof fetch>();

/** The app as iOS starts it, with no connection: nothing in memory, only what the phone kept. */
async function startApp() {
  answer.mockRejectedValue(new TypeError("Network request failed"));
  vi.resetModules();
  const auth = await import("./auth-store");
  const { useConversationListStore } = await import(
    "@/features/chat/chat-stores"
  );
  const { useDraftStore } = await import("@/features/chat/draft-store");
  return {
    ...auth,
    /** Whoever holds the code signs in; the server names them. */
    signIn: (name: string) => {
      answer.mockImplementation(async () =>
        Response.json({
          token: `gmd_${name}`,
          user: { user_id: name, name, email: `${name}@example.test` },
        }),
      );
      return auth.completeQrLogin(ORIGIN, `code-of-${name}`);
    },
    write: () => {
      const { upsertConversations } = useConversationListStore.getState();
      upsertConversations([
        {
          id: LISBON,
          title: "Lisbon trip",
          awaitingApproval: false,
          createdAt: new Date(),
          updatedAt: new Date(),
        },
      ]);
      useDraftStore.getState().setDraft("On my way");
    },
    saved: () => ({
      chats: useConversationListStore
        .getState()
        .conversations.map(({ title }) => title),
      drafts: Object.values(useDraftStore.getState().drafts).filter(Boolean),
    }),
  };
}

const OF_ADA = { chats: ["Lisbon trip"], drafts: ["On my way"] };
const NOTHING = { chats: [], drafts: [] };
const settle = () => new Promise((done) => setTimeout(done, 20));

// The first load compiles all of it, which is no part of what a test waits for.
beforeAll(async () => {
  await import("./auth-store");
  await import("@/features/chat/draft-store");
}, 120_000);
beforeEach(() => {
  eraseDatabases();
  keychain.clear();
  answer.mockReset();
  vi.stubGlobal("fetch", answer);
  vi.restoreAllMocks();
});

describe("what the phone saved", () => {
  it("is there again for the person who saved it", async () => {
    const app = await startApp();
    await app.signIn("ada");
    app.write();
    await settle();
    const later = await startApp();
    await later.restoreSession();
    expect(later.saved()).toEqual(OF_ADA);
  });

  it("is not shown to someone whose sign-in the app was closed in the middle of", async () => {
    const app = await startApp();
    await app.signIn("cara");
    await app.signIn("ada");
    app.write();
    await settle();

    const { setItemAsync } = phoneModules.secureStore;
    const reached = new Promise<void>((stored) => {
      vi.spyOn(phoneModules.secureStore, "setItemAsync").mockImplementation(
        async (key, value) => {
          await setItemAsync(key, value);
          if (!value.includes("gmd_ben") || !value.includes("user")) return;
          stored();
          // Closed here: nothing after this write ever runs.
          await new Promise(() => undefined);
        },
      );
    });
    void app.signIn("ben");
    await reached;
    vi.restoreAllMocks();

    const later = await startApp();
    await later.restoreSession();
    expect([...keychain.values()].join()).toContain("gmd_ben");
    expect(later.saved()).toEqual(NOTHING);
    await settle();
    const again = await startApp();
    await again.restoreSession();
    expect(again.saved()).toEqual(NOTHING);
  });

  it("is gone for the next person, and for them once they are back", async () => {
    const app = await startApp();
    await app.signIn("ada");
    app.write();
    await settle();
    await app.signIn("ben");
    expect(app.saved()).toEqual(NOTHING);
    const later = await startApp();
    await later.restoreSession();
    expect(later.saved()).toEqual(NOTHING);
    await later.signIn("ada");
    expect(later.saved()).toEqual(NOTHING);
    later.write();
    await settle();
    const again = await startApp();
    await again.restoreSession();
    expect(again.saved()).toEqual(OF_ADA);
  });

  it("stays with a person who updates from a version that did not say whose it was", async () => {
    const app = await startApp();
    await app.signIn("ada");
    app.write();
    await settle();
    const { openDatabaseSync } = await import("expo-sqlite");
    openDatabaseSync("chats.db").execSync("DROP TABLE IF EXISTS owner");
    const later = await startApp();
    await later.restoreSession();
    expect(later.saved()).toEqual(OF_ADA);
  });
});
