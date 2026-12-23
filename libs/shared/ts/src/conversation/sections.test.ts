import { describe, expect, it } from "vitest";
import type { ConversationRecord } from "./list.types";
import { conversationSections } from "./sections";

const NOW = new Date(2026, 11, 22, 12);
const chat = (
  id: string,
  daysAgo: number,
  fields: Partial<ConversationRecord> = {},
): ConversationRecord => {
  const at = new Date(2026, 11, 22 - daysAgo, 9);
  return {
    id,
    title: id,
    awaitingApproval: false,
    createdAt: at,
    updatedAt: at,
    ...fields,
  };
};

const shown = (conversations: ConversationRecord[]) =>
  conversationSections(conversations, NOW).map(({ label, conversations }) => [
    label,
    conversations.map(({ id }) => id),
  ]);

describe("conversationSections", () => {
  it("orders the sections by age, each newest first, and leaves empty ones out", () => {
    expect(
      shown([chat("old", 90), chat("b", 5), chat("today", 0), chat("a", 3)]),
    ).toEqual([
      ["Today", ["today"]],
      ["Previous 7 days", ["a", "b"]],
      ["All time", ["old"]],
    ]);
  });

  it("puts what GAIA started on its own, and a starred chat under its date too", () => {
    expect(
      shown([
        chat("brief", 0, { isSystemGenerated: true }),
        chat("star", 1, { starred: true }),
      ]),
    ).toEqual([
      ["Created by GAIA", ["brief"]],
      ["Starred Chats", ["star"]],
      ["Yesterday", ["star"]],
    ]);
  });

  it("leaves out a chat the server never lists", () => {
    expect(shown([chat("todo", 0, { listed: false })])).toEqual([]);
  });
});
