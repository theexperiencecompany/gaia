/**
 * Tool-card builders: the `tool_data` / `timeline.cards` payloads the web
 * renders, turned into the cards bots send. Built from the shared gallery
 * fixtures where one exists, so a payload change breaks the web gallery and
 * these together.
 */
import type { IntegrationConnectionData, RateLimitData } from "@gaia/shared";
import {
  type Card,
  expandTimelineCard,
  renderCardText,
} from "@gaia/shared/bots";
import { getFixture } from "@gaia/shared/chat/fixtures";
import { describe, expect, it } from "vitest";
import type { BotIntegrationConnectionData } from "../../../../../libs/shared/ts/src/bots/cards/builders/integration-connection";
import {
  type CardSourceEntry,
  cardAfterTap,
  toolCardsFor,
} from "../../../../../libs/shared/ts/src/bots/cards/registry";

/** The one card an entry posts; fails the test when it posts none or several. */
function postedCard(entry: CardSourceEntry): Card {
  const cards = toolCardsFor(entry);
  expect(cards).toHaveLength(1);
  return cards[0].card;
}

const connectFixture = getFixture("integration_connection_required")
  ?.data as IntegrationConnectionData;

function connectCard(overrides: Partial<BotIntegrationConnectionData> = {}) {
  return postedCard({
    tool_name: "integration_connection_required",
    data: { ...connectFixture, ...overrides },
  });
}

describe("integration_connection_required card", () => {
  it("offers a one-tap connect button with the link's lifetime", () => {
    const card = connectCard({
      connect_url: "https://heygaia.io/connect/7f3c9a",
      connect_url_valid_minutes: 60,
    });
    expect(card.title).toBe("Connect Google Calendar");
    expect(card.actions).toEqual([
      {
        kind: "link",
        label: "Connect Google Calendar",
        url: "https://heygaia.io/connect/7f3c9a",
      },
    ]);
    expect(card.footer).toBe("Link works for 60 minutes");
  });

  it("says Reconnect when the connection expired", () => {
    expect(
      connectCard({
        expired: true,
        connect_url: "https://heygaia.io/connect/7f3c9a",
        connect_url_valid_minutes: 60,
      }).actions[0]?.label,
    ).toBe("Reconnect Google Calendar");
  });

  it("points to the integrations page when no login-free link exists", () => {
    const card = connectCard({
      connect_url: "https://heygaia.io/integrations",
      connect_url_valid_minutes: null,
    });
    expect(card.actions).toEqual([
      {
        kind: "link",
        label: "Open integrations",
        url: "https://heygaia.io/integrations",
      },
    ]);
    expect(card.footer).toBeUndefined();
  });

  it("names a key once when the integration's own name ends in API", () => {
    const card = connectCard({
      integration_name: "Resend API",
      needs_api_key: true,
      connect_url: "https://heygaia.io/c/conv-1",
      connect_url_valid_minutes: null,
    });
    expect(card.title).toBe("Add your Resend API key");
    expect(card.actions).toEqual([
      {
        kind: "link",
        label: "Add API key",
        url: "https://heygaia.io/c/conv-1",
      },
    ]);
  });

  it("says a refused key expired and asks for a new one", () => {
    const card = connectCard({
      integration_name: "Resend",
      needs_api_key: true,
      expired: true,
    });
    expect(card.title).toBe("Add a new Resend API key");
    expect(card.status).toEqual({
      label: "Connection expired",
      tone: "warning",
    });
  });

  it("posts nothing when the sign-in sends its own link in the chat", () => {
    expect(
      toolCardsFor({
        tool_name: "integration_connection_required",
        data: {
          ...connectFixture,
          connect_sent_in_chat: true,
        },
      }),
    ).toEqual([]);
  });

  it("carries no button when the payload has no link (a UI-run card)", () => {
    const card = connectCard({
      connect_url: null,
      connect_url_valid_minutes: null,
    });
    expect(card.actions).toEqual([]);
    // The chat reply says why: the card carries no sentence of its own.
    expect(card.blocks).toEqual([]);
  });
});

describe("rate_limit_data card", () => {
  const rateLimit = getFixture("rate_limit_data")?.data as RateLimitData;

  it("links the upgrade when one applies and writes no sentence of its own", () => {
    const card = postedCard({
      tool_name: "rate_limit_data",
      data: {
        ...rateLimit,
        feature: "deep_research",
        message: undefined,
        upgrade_url: "https://heygaia.io/checkout/x",
      },
    });
    expect(card.blocks).toEqual([]);
    expect(card.actions).toEqual([
      {
        kind: "link",
        label: "Upgrade to Pro",
        url: "https://heygaia.io/checkout/x",
      },
    ]);
  });

  it("prefers the backend's message and offers no upgrade to a Pro user", () => {
    const card = postedCard({
      tool_name: "rate_limit_data",
      data: {
        feature: "memory_storage",
        message: "You've hit the memory cap.",
        upgrade_url: null,
      },
    });
    expect(renderCardText(card)).toBe(
      "**Limit reached**\n\nYou've hit the memory cap.",
    );
    expect(card.actions).toEqual([]);
  });
});

describe("approval_request card", () => {
  const approval = (status: string, extra: Record<string, unknown> = {}) => ({
    tool_name: "approval_request",
    data: {
      approval_id: "a1",
      tool_call_id: "t1",
      gated_tool_name: "gmail_send",
      integration_name: "Gmail",
      description: {
        headline: "Send the deck to Vee",
        details: [],
        changes: [],
      },
      args_preview: {},
      status,
      outcome: null,
      decider: null,
      action: null,
      feedback: null,
      auto_reason: null,
      asked_at: null,
      always_asks: false,
      ...extra,
    },
  });

  it("shows a waiting approval as its headline with a reply hint", () => {
    const text = renderCardText(postedCard(approval("waiting")));
    expect(text).toContain("**Send the deck to Vee**");
    expect(text).toContain(
      "Reply **yes** to approve, **no** to decline, or tell me what to change.",
    );
  });

  it("numbers an approval that waits beside others, where a reply can use it", () => {
    const text = renderCardText(postedCard(approval("waiting", { number: 2 })));
    expect(text).toContain("**#2 Send the deck to Vee**");
    expect(text).toContain("Reply **yes 2** to approve, **no 2** to decline");
  });

  it("shows how long ago the approval was asked", () => {
    const twoDaysAgo = new Date(
      Date.now() - 2 * 24 * 60 * 60 * 1000,
    ).toISOString();
    const card = postedCard(approval("waiting", { asked_at: twoDaysAgo }));
    expect(card.footer).toContain("asked 2d ago");
  });

  it("shows a changed fact the detail cap left out, and a shown one once", () => {
    const card = postedCard(
      approval("waiting", {
        description: {
          headline: "Send the deck to Vee",
          details: [
            { label: "To", value: "vee@x.com" },
            { label: "Subject", value: "Deck" },
          ],
          changes: [
            { label: "Subject", value: "Deck" },
            { label: "Cc", value: "sam@x.com" },
          ],
        },
      }),
    );
    const fields = card.blocks.flatMap((b) =>
      b.kind === "fields" ? b.fields : [],
    );
    expect(fields).toEqual([
      { label: "To", value: "vee@x.com" },
      { label: "Subject", value: "Deck" },
      { label: "Cc", value: "sam@x.com" },
    ]);
  });

  it("shows every Bcc recipient and attachment, however long the list", () => {
    const bcc = Array.from({ length: 9 }, (_, i) => `person${i}@board.example`);
    const card = postedCard(
      approval("waiting", {
        description: {
          headline: "Email vee@x.com",
          details: [
            { label: "Bcc", value: bcc.join(", ") },
            { label: "Attachments", value: "deck.pdf" },
          ],
          changes: [],
        },
      }),
    );
    const text = renderCardText(card);
    expect(text).toContain("Bcc");
    for (const address of bcc) expect(text).toContain(address);
    expect(text).toContain("deck.pdf");
  });

  it("posts nothing for a settled approval", () => {
    expect(toolCardsFor(approval("approved"))).toEqual([]);
  });

  it("turns a tapped approval into its receipt", () => {
    const receipt = cardAfterTap(approval("approved"), "any");
    expect(receipt?.title).toBe("Approved");
    expect(receipt?.status).toEqual({ label: "Approved", tone: "success" });
    expect(receipt?.actions).toEqual([]);
  });

  it("puts the reply instruction in a block when an approval has no buttons", () => {
    const card = postedCard(approval("waiting"));
    expect(card.actions).toEqual([]);
    expect(card.textHint).toBeUndefined();
    const blockTexts = card.blocks
      .filter((b) => b.kind === "text")
      .map((b) => b.markdown);
    expect(blockTexts.some((t) => t.includes("Reply **yes** to approve"))).toBe(
      true,
    );
    const rendered = renderCardText(card);
    expect(rendered.match(/Reply \*\*yes\*\* to approve/g)).toHaveLength(1);
  });
});

describe("code_data card", () => {
  it("falls back to output.error when data.error is blank", () => {
    const card = postedCard({
      tool_name: "code_data",
      data: {
        status: "error",
        code: "1/0",
        error: "   ",
        output: { error: "ZeroDivisionError" },
      },
    });
    expect(card.title).toBe("Code failed");
    expect(renderCardText(card)).toContain("ZeroDivisionError");
  });
});

describe("email_thread_data card", () => {
  it("posts nothing on bots: web shows the thread view, bots never do", () => {
    const data = {
      subject: "Update",
      messages: [
        {
          from: "vee@fund.com",
          content: { text: "Real body", html: "<p>Real HTML body</p>" },
          snippet: "fallback",
        },
      ],
    };
    expect(toolCardsFor({ tool_name: "email_thread_data", data })).toEqual([]);
    expect(
      expandTimelineCard({ tool_name: "email_thread_data", data: [data] }),
    ).toEqual([]);
  });
});

describe("workflow_draft card", () => {
  it("renders the create instruction as a native text block without duplicating textHint", () => {
    const card = postedCard({
      tool_name: "workflow_draft",
      data: {
        suggested_title: "Daily Digest",
        trigger_type: "manual",
        prompt: "Summarize inbox",
      },
    });
    expect(card.textHint).toBeUndefined();
    const rendered = renderCardText(card);
    expect(rendered.match(/Reply \*\*create\*\* to set it up/g)).toHaveLength(
      1,
    );
  });
});

describe("expandTimelineCard", () => {
  it("deduplicates grouped integration_connection_required entries", () => {
    const expanded = expandTimelineCard({
      tool_name: "integration_connection_required",
      data: [
        { ...connectFixture, integration_id: "gmail" },
        { ...connectFixture, integration_id: "gmail" },
        { ...connectFixture, integration_id: "posthog" },
      ],
    });
    expect(expanded).toHaveLength(2);
  });

  it("flattens grouped email_compose_data batches into a single entry", () => {
    const draft1 = {
      draft_id: "d1",
      to: ["a@test.com"],
      subject: "S1",
      body: "B1",
    };
    const draft2 = {
      draft_id: "d2",
      to: ["b@test.com"],
      subject: "S2",
      body: "B2",
    };
    const expanded = expandTimelineCard({
      tool_name: "email_compose_data",
      data: [[draft1], [draft2]],
    });
    expect(expanded).toEqual([
      { tool_name: "email_compose_data", data: [draft1, draft2] },
    ]);
  });
});

it("posts nothing for a tool bots don't show", () => {
  expect(
    toolCardsFor({ tool_name: "memory_data", data: { memories: [] } }),
  ).toEqual([]);
});

it("posts nothing for search_results: web shows it, bots never do", () => {
  const data = getFixture("search_results")?.data;
  expect(toolCardsFor({ tool_name: "search_results", data })).toEqual([]);
  expect(
    expandTimelineCard({ tool_name: "search_results", data: [data] }),
  ).toEqual([]);
});

describe("email_compose_data card", () => {
  it("opens the saved draft in Gmail from a button, never a link in the text", () => {
    const card = postedCard({
      tool_name: "email_compose_data",
      data: [
        {
          to: ["priya@northwind.io"],
          subject: "Re: prep call",
          body: "Hi Priya, I can't make Monday.",
          open_url: "https://mail.google.com/mail/u/0/#drafts/r-1",
        },
      ],
    });

    expect(card.actions).toContainEqual({
      kind: "link",
      label: "Open in Gmail",
      url: "https://mail.google.com/mail/u/0/#drafts/r-1",
    });
  });

  it("shows the whole email open, since the reply no longer types it out again", () => {
    const body = `Hi Priya,\n\n${"The numbers moved again. ".repeat(80)}\n\nAryan`;
    const card = postedCard({
      tool_name: "email_compose_data",
      data: [{ to: ["a@test.com"], subject: "S", body }],
    });

    const quote = card.blocks.find((block) => block.kind === "quote");
    expect(quote?.markdown).toBe(body);
    expect(quote?.collapsible).toBeFalsy();
  });

  it("has no Open button before Gmail saved the draft", () => {
    const card = postedCard({
      tool_name: "email_compose_data",
      data: [{ to: ["a@test.com"], subject: "S", body: "B" }],
    });

    expect(card.actions?.some((action) => action.kind === "link")).toBe(false);
  });
});
