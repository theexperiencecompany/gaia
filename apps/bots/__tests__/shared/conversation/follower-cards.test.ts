/**
 * ConversationFollower card delivery:
 * - timeline.cards on ReplyItem, NoticeItem, and settled WorkItem (plus held_cards deduplication)
 * - prepareCard enrichment for integration_connection_required, email_compose_data, approval_request
 * - interactive approval cards via surface.sendCard vs the card's own text without it
 * - the web search card and the Gmail thread card are not delivered on any bot platform (web only)
 */
import { getFixture } from "@gaia/shared";
import {
  type Card,
  ConversationFollower,
  type FollowSurface,
} from "@gaia/shared/bots";
import { describe, expect, it, vi } from "vitest";
import { ToolTimelineSchema } from "../../../../../libs/shared/ts/src/conversation/entries";
import {
  approvalAsked,
  groupedTimeline,
  insertFrame,
  noticeItem,
  replyItem,
  screenFrame,
  updateFrame,
  workItem,
} from "../../../../../libs/shared/ts/src/conversation/testing";
import {
  EDITING,
  feed,
  NON_EDITING,
  noticed,
  recorder,
  SLACK,
  sent,
  startAfter,
} from "./follower-platform";

function connectionPayload(id: string, name: string) {
  return {
    integration_id: id,
    integration_name: name,
    category: "productivity",
    message: `Reconnect ${name} to continue.`,
    connect_url: null,
  };
}

/** A web search reply: the agent's words plus the search_results timeline card. */
function searchReply() {
  return {
    ...replyItem("r1", 2, ["The Eiffel Tower is in Paris."], "answered"),
    timeline: groupedTimeline([
      {
        tool_name: "search_results",
        data: getFixture("search_results")?.data,
      },
    ]),
  };
}

function withCardSurface(
  base: FollowSurface,
  cards: Card[],
  prepareCard?: FollowSurface["prepareCard"],
): FollowSurface {
  return {
    ...base,
    sendCard: async (card) => {
      cards.push(card);
    },
    prepareCard,
  };
}

describe("ConversationFollower card delivery", () => {
  it("delivers ReplyItem timeline cards after preparing integration connect links", async () => {
    const { surface: base, calls } = recorder();
    const cards: Card[] = [];
    const prepareCard = vi.fn(async (entry) => ({
      ...entry,
      data: {
        ...(entry.data as Record<string, unknown>),
        connect_url: "https://gaia.test/connect/signed-token",
        connect_url_valid_minutes: 60,
        expired: true,
      },
    }));
    const follower = new ConversationFollower(
      startAfter(0),
      EDITING,
      withCardSurface(base, cards, prepareCard),
      "c1",
    );

    const timeline = groupedTimeline([
      {
        tool_name: "integration_connection_required",
        data: connectionPayload("posthog", "PostHog"),
      },
    ]);
    await feed(follower, [
      screenFrame([]),
      insertFrame({
        ...replyItem("r1", 2, ["Please reconnect PostHog."], "answered"),
        timeline,
      }),
    ]);

    expect(sent(calls).map((s) => s.text)).toEqual([
      "Please reconnect PostHog.",
    ]);
    expect(prepareCard).toHaveBeenCalledTimes(1);
    expect(cards).toHaveLength(1);
    expect(cards[0]?.actions).toEqual([
      {
        kind: "link",
        label: "Reconnect PostHog",
        url: "https://gaia.test/connect/signed-token",
      },
    ]);
  });

  it("falls back to text lines via sendNotice when sendCard is absent (WhatsApp / iMessage)", async () => {
    const { surface, calls } = recorder();
    const follower = new ConversationFollower(
      startAfter(0),
      NON_EDITING,
      surface,
      "c1",
    );

    const timeline = groupedTimeline([
      {
        tool_name: "integration_connection_required",
        data: {
          ...connectionPayload("dodo", "Dodo Payments"),
          connect_url: "https://gaia.test/connect/dodo",
          connect_url_valid_minutes: 60,
        },
      },
    ]);
    await feed(follower, [
      screenFrame([]),
      insertFrame({
        ...noticeItem("n1", 2, "Needs auth"),
        timeline,
      }),
    ]);

    const notices = calls.filter((c) => c.op === "notice");
    expect(notices).toHaveLength(2);
    expect(notices[1]).toEqual({
      op: "notice",
      bubbles: [expect.stringContaining("https://gaia.test/connect/dodo")],
    });
  });

  it("respects held_cards on resume and only renders newly settled work cards", async () => {
    const { surface: base } = recorder();
    const cards: Card[] = [];
    const follower = new ConversationFollower(
      startAfter(5),
      EDITING,
      withCardSurface(base, cards),
      "c1",
    );

    const oldWork = {
      ...workItem("t1", 3, "completed"),
      timeline: groupedTimeline([
        {
          tool_name: "integration_connection_required",
          data: connectionPayload("posthog", "PostHog"),
        },
      ]),
    };
    const updatedWork = {
      ...oldWork,
      seq: 6,
      timeline: groupedTimeline([
        {
          tool_name: "integration_connection_required",
          data: connectionPayload("posthog", "PostHog"),
        },
        {
          tool_name: "integration_connection_required",
          data: connectionPayload("dodo", "Dodo Payments"),
        },
      ]),
    };

    await feed(follower, [
      screenFrame([oldWork], 5, {
        [oldWork.id]: { integration_connection_required: 1 },
      }),
      updateFrame(updatedWork, 6),
    ]);

    expect(cards).toHaveLength(1);
    expect(cards[0]?.title).toContain("Dodo Payments");
  });

  it("posts interactive approval cards via sendCard + prepareCard when supported", async () => {
    const { surface: base, calls } = recorder();
    const cards: Card[] = [];
    const prepareCard = vi.fn(async (entry) => ({
      ...entry,
      data: {
        ...(entry.data as Record<string, unknown>),
        bot_actions: { approve: "tok-approve", deny: "tok-deny" },
      },
    }));
    const follower = new ConversationFollower(
      startAfter(0),
      EDITING,
      withCardSurface(base, cards, prepareCard),
      "c1",
    );

    await feed(follower, [
      screenFrame([]),
      insertFrame(
        workItem("t1", 2, "awaiting_approval", [
          approvalAsked("t1", "appr-1", "Send email to Vee"),
        ]),
      ),
    ]);

    expect(sent(calls)).toEqual([]);
    expect(prepareCard).toHaveBeenCalledTimes(1);
    expect(cards).toHaveLength(1);
    expect(cards[0]?.actions).toEqual([
      {
        kind: "invoke",
        label: "Approve",
        actionId: "tok-approve",
        objectKey: "appr-1",
        style: "primary",
      },
      {
        kind: "invoke",
        label: "Deny",
        actionId: "tok-deny",
        objectKey: "appr-1",
        style: "danger",
      },
      {
        kind: "reply",
        label: "Suggest changes",
        prompt: "revise_approval",
      },
    ]);
  });

  it("sends the approval card's own text on platforms without sendCard", async () => {
    const { surface, calls } = recorder();
    const follower = new ConversationFollower(
      startAfter(0),
      NON_EDITING,
      surface,
      "c1",
    );

    await feed(follower, [
      screenFrame([]),
      insertFrame(
        workItem("t1", 2, "awaiting_approval", [
          approvalAsked("t1", "appr-1", "Send email to Vee"),
        ]),
      ),
    ]);

    const [card, ...rest] = noticed(calls);
    expect(rest).toEqual([]);
    expect(card).toContain("Send email to Vee");
  });

  it("keeps reply instructions on native approval cards even when prepareCard fails", async () => {
    const { surface: base } = recorder();
    const cards: Card[] = [];
    const prepareCard = vi.fn(async () => {
      throw new Error("redis down");
    });
    const follower = new ConversationFollower(
      startAfter(0),
      EDITING,
      withCardSurface(base, cards, prepareCard),
      "c1",
    );

    await feed(follower, [
      screenFrame([]),
      insertFrame(
        workItem("t1", 2, "awaiting_approval", [
          approvalAsked("t1", "appr-1", "Send email to Vee"),
        ]),
      ),
    ]);

    expect(cards).toHaveLength(1);
    expect(cards[0]?.actions).toEqual([]);
    expect(
      cards[0]?.blocks.some(
        (b) =>
          b.kind === "text" && b.markdown.includes("Reply **yes** to approve"),
      ),
    ).toBe(true);
  });

  it("does not deliver the web search card on Telegram, in any form", async () => {
    const { surface: base, calls } = recorder();
    const cards: Card[] = [];
    const follower = new ConversationFollower(
      startAfter(0),
      EDITING,
      withCardSurface(base, cards),
      "c1",
    );

    await feed(follower, [screenFrame([]), insertFrame(searchReply())]);

    expect(cards).toEqual([]);
    // The reply itself still lands; the card's text (its results) never does,
    // not even as the text fallback a card without sendCard would get.
    expect(sent(calls).map((s) => s.text)).toEqual([
      "The Eiffel Tower is in Paris.",
    ]);
    const notices = calls.filter((c) => c.op === "notice");
    expect(notices).toEqual([]);
  });

  it("does not deliver the web search card on Slack either", async () => {
    const { surface: base, calls } = recorder();
    const cards: Card[] = [];
    const follower = new ConversationFollower(
      startAfter(0),
      SLACK,
      withCardSurface(base, cards),
      "c1",
    );

    await feed(follower, [screenFrame([]), insertFrame(searchReply())]);

    expect(cards).toEqual([]);
    expect(sent(calls).map((s) => s.text)).toEqual([
      "The Eiffel Tower is in Paris.",
    ]);
    expect(calls.filter((c) => c.op === "notice")).toEqual([]);
  });

  it("does not fall back to the web search card's text on WhatsApp", async () => {
    const { surface, calls } = recorder();
    const follower = new ConversationFollower(
      startAfter(0),
      NON_EDITING,
      surface,
      "c1",
    );

    await feed(follower, [screenFrame([]), insertFrame(searchReply())]);

    expect(sent(calls).map((s) => s.text)).toEqual([
      "The Eiffel Tower is in Paris.",
    ]);
    expect(calls.filter((c) => c.op === "notice")).toEqual([]);
  });

  it("does not deliver the Gmail thread card on WhatsApp, not even as text", async () => {
    const { surface, calls } = recorder();
    const follower = new ConversationFollower(
      startAfter(0),
      NON_EDITING,
      surface,
      "c1",
    );
    // email_thread_data is not a grouped card: its timeline data is the
    // thread object itself, not a list of them.
    const timeline = ToolTimelineSchema.parse({
      steps: [],
      cards: [
        {
          key: "email-thread",
          card: {
            tool_name: "email_thread_data",
            tool_category: "",
            data: {
              subject: "Update",
              messages: [
                {
                  from: "vee@fund.com",
                  content: { text: "Real body" },
                  snippet: "fallback",
                },
              ],
            },
            timestamp: null,
          },
        },
      ],
      progress: null,
    });

    await feed(follower, [
      screenFrame([]),
      insertFrame({
        ...replyItem("r1", 2, ["Here is the update."], "answered"),
        timeline,
      }),
    ]);

    expect(sent(calls).map((s) => s.text)).toEqual(["Here is the update."]);
    expect(calls.filter((c) => c.op === "notice")).toEqual([]);
  });

  describe("a notice's links", () => {
    const LINK = { label: "Open in GAIA", url: "https://gaia.test/c/todo-1" };
    const asking = {
      ...noticeItem("n1", 2, "Can I email Bob the Q3 numbers?"),
      links: [LINK],
    };

    it("ride as a button on its text where the platform has buttons, never in the text", async () => {
      const { surface: base, calls } = recorder();
      const cards: Card[] = [];
      const follower = new ConversationFollower(
        startAfter(0),
        EDITING,
        withCardSurface(base, cards),
        "c1",
      );
      await feed(follower, [screenFrame([]), insertFrame(asking)]);

      expect(cards).toEqual([
        {
          blocks: [
            { kind: "text", markdown: "Can I email Bob the Q3 numbers?" },
          ],
          actions: [{ kind: "link", ...LINK }],
        },
      ]);
      expect(calls.filter((c) => c.op === "notice")).toEqual([]);
    });

    it("come after the answers to what the notice asks, one button each", async () => {
      const { surface: base } = recorder();
      const cards: Card[] = [];
      const follower = new ConversationFollower(
        startAfter(0),
        EDITING,
        withCardSurface(base, cards),
        "c1",
      );
      await feed(follower, [
        screenFrame([]),
        insertFrame({
          ...asking,
          answers: [
            { label: "Yes", action_id: "a1" },
            { label: "No", action_id: "a2" },
          ],
        }),
      ]);

      expect(cards[0]?.actions).toEqual([
        { kind: "invoke", label: "Yes", actionId: "a1", objectKey: "n1" },
        { kind: "invoke", label: "No", actionId: "a2", objectKey: "n1" },
        { kind: "link", ...LINK },
      ]);
    });

    it("keep an overlong last bubble whole: the card holds its final chunk, the earlier chunks go as text", async () => {
      const paragraphs = ["A", "B", "C", "D", "E", "F"].map((c) =>
        c.repeat(1000),
      );
      const { surface: base, calls } = recorder();
      const cards: Card[] = [];
      const follower = new ConversationFollower(
        startAfter(0),
        EDITING,
        withCardSurface(base, cards),
        "c1",
      );
      await feed(follower, [
        screenFrame([]),
        insertFrame({
          ...noticeItem("n1", 2, paragraphs.join("\n\n")),
          links: [LINK],
        }),
      ]);

      const [card] = cards;
      const cardText =
        card?.blocks[0]?.kind === "text" ? card.blocks[0].markdown : "";
      expect(cardText.length).toBeLessThanOrEqual(4096);
      expect(cardText).toContain("F".repeat(1000));
      expect(noticed(calls).join("")).toContain("A".repeat(1000));
    });

    it("follow the text as the bare URL where the platform has no buttons", async () => {
      const { surface, calls } = recorder();
      const follower = new ConversationFollower(
        startAfter(0),
        NON_EDITING,
        surface,
        "c1",
      );
      await feed(follower, [screenFrame([]), insertFrame(asking)]);

      const [text, ...rest] = noticed(calls);
      expect(rest).toEqual([]);
      expect(text).toContain("Can I email Bob the Q3 numbers?");
      expect(text).toContain(LINK.url);
      expect(text).not.toContain(LINK.label);
    });
  });
});
