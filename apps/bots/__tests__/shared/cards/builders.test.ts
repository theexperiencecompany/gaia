/**
 * Tool-card builders: the `tool_data` / `timeline.cards` payloads the web
 * renders, turned into the cards bots send. Built from the shared gallery
 * fixtures where one exists, so a payload change breaks the web gallery and
 * these together.
 */
import {
  getFixture,
  type IntegrationConnectionData,
  type RateLimitData,
} from "@gaia/shared";
import {
  type Card,
  expandTimelineCard,
  renderCardText,
} from "@gaia/shared/bots";
import { describe, expect, it } from "vitest";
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

function connectCard(overrides: Partial<IntegrationConnectionData> = {}) {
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

  it("carries no button when the payload has no link (a UI-run card)", () => {
    const card = connectCard({
      connect_url: null,
      connect_url_valid_minutes: null,
    });
    expect(card.actions).toEqual([]);
    expect(renderCardText(card)).toContain(connectFixture.message);
  });
});

describe("rate_limit_data card", () => {
  const rateLimit = getFixture("rate_limit_data")?.data as RateLimitData;

  it("names the feature and links the upgrade when one applies", () => {
    const card = postedCard({
      tool_name: "rate_limit_data",
      data: {
        ...rateLimit,
        feature: "deep_research",
        message: undefined,
        upgrade_url: "https://heygaia.io/checkout/x",
      },
    });
    expect(renderCardText(card)).toContain(
      "You've reached your Deep Research limit.",
    );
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
        question: "Send this email?",
        confirm: "Send email",
        details: [],
        changes: [],
        change_note: null,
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

  it("asks a waiting approval with a reply hint and its question", () => {
    const text = renderCardText(postedCard(approval("waiting")));
    expect(text).toContain("**Send the deck to Vee**");
    expect(text).toContain("Send this email?");
    expect(text).toContain(
      "Reply **yes** to approve, **no** to decline, or tell me what to change.",
    );
  });

  it("names a re-ask's change once, in the question that leads with it", () => {
    const text = renderCardText(
      postedCard(
        approval("waiting", {
          description: {
            headline: "Send the deck to Vee",
            question: "Updated subject to Deck v2 — still OK to send it?",
            confirm: "Send email",
            details: [],
            changes: [],
            change_note: "Updated subject to Deck v2",
          },
        }),
      ),
    );
    expect(text.split("Updated subject to Deck v2")).toHaveLength(2);
  });

  it("keeps the change note when there is no question to carry it", () => {
    const text = renderCardText(
      postedCard(
        approval("waiting", {
          description: {
            headline: "Send the deck to Vee",
            question: null,
            confirm: "Send email",
            details: [],
            changes: [],
            change_note: "Updated subject to Deck v2",
          },
        }),
      ),
    );
    expect(text).toContain("Updated subject to Deck v2");
  });

  it("shows how long ago the approval was asked", () => {
    const twoDaysAgo = new Date(
      Date.now() - 2 * 24 * 60 * 60 * 1000,
    ).toISOString();
    const card = postedCard(approval("waiting", { asked_at: twoDaysAgo }));
    expect(card.footer).toContain("asked 2d ago");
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
