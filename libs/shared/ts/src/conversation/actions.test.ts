import { beforeEach, describe, expect, it, vi } from "vitest";
import { create } from "zustand";
import { createConversationActions } from "./actions";
import { conversationListSlice } from "./list";
import type { ConversationListState, ConversationRecord } from "./list.types";

const AT = new Date("2026-01-01T00:00:00Z");
const chat = (
  fields: Partial<ConversationRecord> = {},
): ConversationRecord => ({
  id: "c1",
  title: "Plans",
  description: "Plans",
  starred: false,
  isUnread: false,
  awaitingApproval: false,
  createdAt: AT,
  updatedAt: AT,
  ...fields,
});

/** One device's list, with a server that accepts or refuses everything. */
function device(records: ConversationRecord[], refusal?: Error) {
  const useList = create<ConversationListState>((set) =>
    conversationListSlice(set),
  );
  useList.getState().setConversations(records);
  const saved = {
    update: vi.fn(async () => undefined),
    remove: vi.fn(async () => undefined),
  };
  const answer = () => (refusal ? Promise.reject(refusal) : Promise.resolve());
  const server = {
    star: vi.fn(answer),
    rename: vi.fn(answer),
    markRead: vi.fn(answer),
    markUnread: vi.fn(answer),
    remove: vi.fn(answer),
  };
  const actions = createConversationActions({
    list: useList.getState,
    storage: saved,
    ...server,
  });
  return { actions, saved, server, list: useList.getState };
}

describe("acting on a conversation in the list", () => {
  let offline: Error;
  beforeEach(() => {
    offline = new Error("offline");
  });

  it("shows a new name before the server answers, and saves it once it has", async () => {
    const { actions, saved, list } = device([chat()]);
    const renamed = actions.rename("c1", "Trip");
    expect(list().conversations[0].title).toBe("Trip");
    expect(saved.update).not.toHaveBeenCalled();
    await renamed;
    expect(saved.update).toHaveBeenCalledWith("c1", {
      title: "Trip",
      description: "Trip",
    });
  });

  it("puts back only what it changed when the server refuses", async () => {
    const { actions, saved, list } = device([chat()], offline);
    const starred = actions.setStarred("c1", true);
    list().updateConversation("c1", { title: "Renamed meanwhile" });
    await expect(starred).rejects.toBe(offline);
    expect(list().conversations[0]).toMatchObject({
      starred: false,
      title: "Renamed meanwhile",
    });
    expect(saved.update).not.toHaveBeenCalled();
  });

  it("reads an unread conversation as it opens, and leaves a read one alone", async () => {
    const { actions, server, list } = device([
      chat({ isUnread: true }),
      chat({ id: "c2" }),
    ]);
    await actions.open("c1");
    await actions.open("c2");
    expect(server.markRead.mock.calls).toEqual([["c1"]]);
    expect(list().conversations[0].isUnread).toBe(false);
    expect(list().activeConversationId).toBe("c2");
  });

  it("deletes at once, and brings the conversation back when the server refuses", async () => {
    const gone = device([chat()]);
    await gone.actions.remove("c1");
    expect(gone.list().conversations).toEqual([]);
    expect(gone.saved.remove).toHaveBeenCalledWith(["c1"]);

    const refused = device([chat()], offline);
    await expect(refused.actions.remove("c1")).rejects.toBe(offline);
    expect(refused.list().conversations).toEqual([chat()]);
    expect(refused.saved.remove).not.toHaveBeenCalled();
  });
});
