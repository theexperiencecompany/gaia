import type { ConversationSummary } from "@gaia/shared/api/generated";
import {
  buildAuthLinkMessage,
  buildPlanRequiredMessage,
  convertToDiscordMarkdown,
  convertToImessageText,
  convertToSlackMrkdwn,
  convertToTelegramHtml,
  convertToWhatsAppMarkdown,
  escapeHtml,
  formatBotError,
  formatConversation,
  formatConversationList,
  formatTodo,
  formatTodoList,
  formatWorkflow,
  formatWorkflowList,
  GaiaApiError,
  htmlToPlainText,
  renderForPlatform,
} from "@gaia/shared/bots";
import { afterAll, describe, expect, it, vi } from "vitest";
import { serverTodo, serverWorkflow } from "../helpers/api-fixtures";

// ---------------------------------------------------------------------------
// formatWorkflow
// ---------------------------------------------------------------------------
describe("formatWorkflow", () => {
  const base = serverWorkflow({
    id: "wf-1",
    title: "My Workflow",
    description: "Does things",
  });

  it("shows check emoji for an activated workflow", () => {
    const result = formatWorkflow({ ...base, activated: true });
    expect(result).toContain("\u2705");
  });

  it("shows pause emoji for a deactivated workflow", () => {
    const result = formatWorkflow({ ...base, activated: false });
    expect(result).toContain("\u23F8");
    expect(result).not.toContain("\u2705");
  });

  it("includes title, ID, and description", () => {
    const result = formatWorkflow(base);
    expect(result).toContain("**My Workflow**");
    expect(result).toContain("`wf-1`");
    expect(result).toContain("Does things");
  });

  it('shows "No description" when description is empty', () => {
    const result = formatWorkflow({ ...base, description: "" });
    expect(result).toContain("No description");
  });
});

// ---------------------------------------------------------------------------
// formatWorkflowList
// ---------------------------------------------------------------------------
describe("formatWorkflowList", () => {
  it("returns create instruction for empty list", () => {
    const result = formatWorkflowList([]);
    expect(result).toContain("No workflows found");
    expect(result).toContain("/workflow create");
  });

  it("formats multiple workflows joined by double newlines", () => {
    const result = formatWorkflowList([
      serverWorkflow({ id: "1", title: "A" }),
      serverWorkflow({ id: "2", title: "B", activated: false }),
    ]);
    expect(result).toContain("**A**");
    expect(result).toContain("**B**");
    expect(result.split("\n\n").length).toBeGreaterThanOrEqual(2);
  });
});

// ---------------------------------------------------------------------------
// formatTodo
// ---------------------------------------------------------------------------
describe("formatTodo", () => {
  const base = serverTodo({ id: "t-1", title: "Buy milk" });

  it("shows checked checkbox for completed todo", () => {
    const result = formatTodo({ ...base, completed: true });
    expect(result).toContain("\u2611");
  });

  it("shows empty checkbox for incomplete todo", () => {
    const result = formatTodo({ ...base, completed: false });
    expect(result).toContain("\u2B1C");
  });

  it("uppercases priority", () => {
    const result = formatTodo({ ...base, priority: "high" });
    expect(result).toContain("[HIGH]");
  });

  it("formats due date correctly", () => {
    const result = formatTodo({ ...base, due_date: "2026-06-15T00:00:00Z" });
    expect(result).toContain("Due:");
    // The exact locale format varies, but it should contain the date
    expect(result).toMatch(/Due:\s*\d/);
  });

  it("omits the priority tag for priority none", () => {
    const result = formatTodo({ ...base, priority: "none" });
    expect(result).not.toContain("[");
  });

  it("omits due date when not set", () => {
    const result = formatTodo(base);
    expect(result).not.toContain("Due:");
  });
});

// ---------------------------------------------------------------------------
// formatTodoList
// ---------------------------------------------------------------------------
describe("formatTodoList", () => {
  it("returns create instruction for empty list", () => {
    const result = formatTodoList([]);
    expect(result).toContain("No todos found");
    expect(result).toContain("/todo add");
  });

  it("formats multiple todos joined by double newlines", () => {
    const result = formatTodoList([
      serverTodo({ id: "1", title: "A" }),
      serverTodo({ id: "2", title: "B", completed: true }),
    ]);
    expect(result).toContain("**A**");
    expect(result).toContain("**B**");
  });
});

// ---------------------------------------------------------------------------
// formatConversation
// ---------------------------------------------------------------------------
describe("formatConversation", () => {
  const base: Pick<ConversationSummary, "description" | "url"> = {
    url: "https://app.gaia.com/c/c-1",
    description: "Chat about cats",
  };
  it("includes the description as the title and the URL", () => {
    const result = formatConversation(base);
    expect(result).toContain("**Chat about cats**");
    expect(result).toContain("https://app.gaia.com/c/c-1");
  });

  it('shows "Untitled Conversation" when the description is missing', () => {
    const result = formatConversation({ ...base, description: null });
    expect(result).toContain("Untitled Conversation");
  });
});

// ---------------------------------------------------------------------------
// formatConversationList
// ---------------------------------------------------------------------------
describe("formatConversationList", () => {
  it("returns empty list message", () => {
    const result = formatConversationList([]);
    expect(result).toContain("No conversations found");
  });

  it("joins multiple conversations with double newlines", () => {
    const conversations: Pick<ConversationSummary, "description" | "url">[] = [
      { url: "https://app.gaia.com/c/1", description: "A" },
      { url: "https://app.gaia.com/c/2", description: "B" },
    ];
    const result = formatConversationList(conversations);
    expect(result).toContain("**A**");
    expect(result).toContain("**B**");
    expect(result).toContain("/c/1");
    expect(result).toContain("/c/2");
  });
});

// ---------------------------------------------------------------------------
// convertToTelegramHtml — Telegram HTML parse mode
// ---------------------------------------------------------------------------
describe("convertToTelegramHtml", () => {
  // Regression guards: legacy Markdown parsed an auth token's underscores as
  // italics and silently dropped them, corrupting the link. Asserting observable
  // output catches any parse mode that mangles URLs/underscores.

  it("keeps underscores in a bare URL intact (no italic, nothing dropped)", () => {
    const out = convertToTelegramHtml(
      "Open: http://localhost:3000/auth?platform=telegram&token=AjJD_TFC2_1Fgn",
    );
    expect(out).toContain("token=AjJD_TFC2_1Fgn");
    expect(out).not.toContain("<i>");
  });

  it("renders a markdown link with an underscored URL as a clickable anchor", () => {
    expect(
      convertToTelegramHtml("[docs](https://docs.heygaia.io/getting_started)"),
    ).toBe('<a href="https://docs.heygaia.io/getting_started">docs</a>');
  });

  it("does not italicize snake_case identifiers", () => {
    expect(convertToTelegramHtml("set user_id and api_key")).toBe(
      "set user_id and api_key",
    );
  });

  it("escapes &, <, > so user text can never break the markup", () => {
    expect(convertToTelegramHtml("use <input> & <b> tags")).toBe(
      "use &lt;input&gt; &amp; &lt;b&gt; tags",
    );
  });

  it("keeps text shaped like a placeholder from repeating a link", () => {
    const out = convertToTelegramHtml(
      "[x](https://a.example) \uE0000\uE000 end",
    );
    expect(out).toBe('<a href="https://a.example">x</a> 0 end');
  });

  it("does not collide with ' N ' substrings in ordinary text", () => {
    // The internal placeholder sentinel must never match real text.
    expect(convertToTelegramHtml("I have 3 apples and 12 oranges")).toBe(
      "I have 3 apples and 12 oranges",
    );
  });

  it("converts **bold** to <b>", () => {
    expect(convertToTelegramHtml("Hello **world**")).toBe("Hello <b>world</b>");
  });

  it("converts *italic* and _italic_ to <i>", () => {
    expect(convertToTelegramHtml("a *b* and _c_")).toBe(
      "a <i>b</i> and <i>c</i>",
    );
  });

  it("converts ***bold italic*** to nested <b><i>", () => {
    expect(convertToTelegramHtml("***x***")).toBe("<b><i>x</i></b>");
  });

  it("converts ~~strike~~ to <s>", () => {
    expect(convertToTelegramHtml("~~gone~~")).toBe("<s>gone</s>");
  });

  it("converts a heading to bold (Telegram HTML has no headings)", () => {
    expect(convertToTelegramHtml("# My Heading")).toBe("<b>My Heading</b>");
  });

  it("converts list bullets to • and strips horizontal rules", () => {
    expect(convertToTelegramHtml("- one\n- two")).toBe("• one\n• two");
    expect(convertToTelegramHtml("above\n---\nbelow")).toBe("above\n\nbelow");
  });

  it("wraps inline code in <code> with its contents escaped", () => {
    expect(convertToTelegramHtml("run `a < b`")).toBe(
      "run <code>a &lt; b</code>",
    );
  });

  it("wraps a fenced block in <pre><code> with a language class, escaped", () => {
    expect(convertToTelegramHtml("```python\nx = a < b\n```")).toBe(
      '<pre><code class="language-python">x = a &lt; b</code></pre>',
    );
  });

  it("does not convert markdown inside a fenced code block", () => {
    expect(convertToTelegramHtml("```\n**not bold**\n```")).toBe(
      "<pre>**not bold**</pre>",
    );
  });
});

// ---------------------------------------------------------------------------
// escapeHtml / htmlToPlainText — Telegram HTML helpers
// ---------------------------------------------------------------------------
describe("escapeHtml", () => {
  it("escapes only the three HTML-special characters", () => {
    expect(escapeHtml('a & b < c > d "e"')).toBe('a &amp; b &lt; c &gt; d "e"');
  });
});

describe("htmlToPlainText", () => {
  it("strips tags and decodes entities for the plain-text fallback", () => {
    expect(
      htmlToPlainText('<b>Hi</b> <a href="https://x.io/a_b">link</a> a &lt; b'),
    ).toBe("Hi link a < b");
  });

  it("round-trips escaped ampersands without double-decoding", () => {
    expect(htmlToPlainText("Tom &amp;amp; Jerry")).toBe("Tom &amp; Jerry");
  });
});

// ---------------------------------------------------------------------------
// convertToSlackMrkdwn
// ---------------------------------------------------------------------------
describe("convertToSlackMrkdwn", () => {
  it("converts **bold** to *bold*", () => {
    // slackify-markdown pads *bold* with zero-width spaces (a Slack word-boundary
    // technique); assert the meaningful conversion without depending on them.
    const slackBold = convertToSlackMrkdwn("Hello **world**");
    expect(slackBold).toContain("*world*");
    expect(slackBold).not.toContain("**world**");
  });

  it("converts [label](url) to <url|label>", () => {
    expect(convertToSlackMrkdwn("[Click here](https://example.com)")).toBe(
      "<https://example.com|Click here>",
    );
  });

  it("converts # Heading to *Heading*", () => {
    expect(convertToSlackMrkdwn("## Sub Heading")).toBe("*Sub Heading*");
  });

  it("preserves code blocks unchanged", () => {
    const input = "```\nsome code\n```";
    expect(convertToSlackMrkdwn(input)).toBe(input);
  });

  it("escapes <, >, & in narrative so a stray tag can't break the message", () => {
    // slackify escapes stray angle brackets in prose but passes balanced HTML
    // tags through; Slack renders them inert (it never executes HTML).
    expect(convertToSlackMrkdwn("compare a < b and use <script>")).toBe(
      "compare a &lt; b and use <script>",
    );
  });

  it("escapes the link label but leaves the URL (with & and _) verbatim", () => {
    expect(convertToSlackMrkdwn("[a<b](https://x.io/a_b?x=1&y=2)")).toBe(
      "<https://x.io/a_b?x=1&y=2|a&lt;b>",
    );
  });

  it("converts ~~strike~~ to single-tilde ~strike~", () => {
    expect(convertToSlackMrkdwn("~~gone~~")).toContain("~gone~");
  });
});

// ---------------------------------------------------------------------------
// convertToWhatsAppMarkdown
// ---------------------------------------------------------------------------
describe("convertToWhatsAppMarkdown", () => {
  it("converts **bold** to *bold*", () => {
    expect(convertToWhatsAppMarkdown("Hello **world**")).toBe("Hello *world*");
  });

  it("converts ***bold italic*** to *bold*", () => {
    expect(convertToWhatsAppMarkdown("***text***")).toBe("*text*");
  });

  it("converts [label](url) to label (url)", () => {
    expect(convertToWhatsAppMarkdown("[Click here](https://example.com)")).toBe(
      "Click here (https://example.com)",
    );
  });

  it("converts # Heading to *Heading*", () => {
    expect(convertToWhatsAppMarkdown("# My Heading")).toBe("*My Heading*");
  });

  it("converts ## Sub Heading to *Sub Heading*", () => {
    expect(convertToWhatsAppMarkdown("## Sub Heading")).toBe("*Sub Heading*");
  });

  it("strips > quote prefix", () => {
    expect(convertToWhatsAppMarkdown("> quoted text")).toBe("quoted text");
  });

  it("removes --- horizontal rule", () => {
    expect(convertToWhatsAppMarkdown("above\n---\nbelow")).toBe(
      "above\n\nbelow",
    );
  });

  it("preserves code blocks unchanged", () => {
    const input = "```\nconst x = 1;\n```";
    expect(convertToWhatsAppMarkdown(input)).toBe(input);
  });

  it("does not convert **bold** inside code blocks", () => {
    const input = "```\n**not bold**\n```";
    expect(convertToWhatsAppMarkdown(input)).toBe(input);
  });

  it("handles mixed content with code blocks, bold, and links", () => {
    const input =
      "**bold** and [link](https://x.com)\n```\ncode **here**\n```\n**more**";
    const result = convertToWhatsAppMarkdown(input);
    expect(result).toContain("*bold*");
    expect(result).toContain("link (https://x.com)");
    expect(result).toContain("```\ncode **here**\n```");
    expect(result).toContain("*more*");
  });

  it("converts field values with **Name:** pattern to *Name:*", () => {
    expect(convertToWhatsAppMarkdown("**Name:** Aryan")).toBe("*Name:* Aryan");
  });

  it("keeps the line after an empty heading marker", () => {
    expect(convertToWhatsAppMarkdown("#\nBody")).toBe("#\nBody");
  });

  it("keeps the blank line a bare > quote marker introduces", () => {
    expect(convertToWhatsAppMarkdown("> quote\n>\nnext")).toBe("quote\n\nnext");
  });

  it("does not let a bare bullet marker swallow the next line", () => {
    expect(convertToWhatsAppMarkdown("- item\n-\nnext")).toBe(
      "• item\n-\nnext",
    );
  });
});

// ---------------------------------------------------------------------------
// convertToImessageText
// ---------------------------------------------------------------------------
describe("convertToImessageText", () => {
  it("strips **bold** markers", () => {
    expect(convertToImessageText("Hello **world**")).toBe("Hello world");
  });

  it("strips ***bold italic*** markers", () => {
    expect(convertToImessageText("***text***")).toBe("text");
  });

  it("converts [label](url) to label (url)", () => {
    expect(convertToImessageText("[Click here](https://example.com)")).toBe(
      "Click here (https://example.com)",
    );
  });

  it("strips heading prefixes", () => {
    expect(convertToImessageText("# My Heading")).toBe("My Heading");
    expect(convertToImessageText("## Sub Heading")).toBe("Sub Heading");
  });

  it("strips inline code backticks", () => {
    expect(convertToImessageText("run `pnpm install` now")).toBe(
      "run pnpm install now",
    );
  });

  it("converts - bullets to •", () => {
    expect(convertToImessageText("- one\n- two")).toBe("• one\n• two");
  });

  it("strips > quote prefix", () => {
    expect(convertToImessageText("> quoted text")).toBe("quoted text");
  });

  it("removes --- horizontal rule", () => {
    expect(convertToImessageText("above\n---\nbelow")).toBe("above\n\nbelow");
  });

  it("preserves fenced code blocks unchanged", () => {
    const input = "```\nconst x = 1; // **not bold**\n```";
    expect(convertToImessageText(input)).toBe(input);
  });

  it("keeps the line after an empty heading marker", () => {
    expect(convertToImessageText("#\nBody")).toBe("#\nBody");
  });

  it("keeps the blank line a bare > quote marker introduces", () => {
    expect(convertToImessageText("> quote\n>\nnext")).toBe("quote\n\nnext");
  });

  it("does not let a bare bullet marker swallow the next line", () => {
    expect(convertToImessageText("- item\n-\nnext")).toBe("• item\n-\nnext");
  });
});

// ---------------------------------------------------------------------------
// convertToDiscordMarkdown
// ---------------------------------------------------------------------------
describe("convertToDiscordMarkdown", () => {
  it("converts [label](url) masked links to label (url)", () => {
    expect(convertToDiscordMarkdown("[Click here](https://example.com)")).toBe(
      "Click here (https://example.com)",
    );
  });

  it("leaves native CommonMark (bold, headings) untouched", () => {
    const input = "# Heading\n**bold** and _italic_";
    expect(convertToDiscordMarkdown(input)).toBe(input);
  });

  it("preserves code blocks unchanged", () => {
    const input = "```\n[not a link](x)\n```";
    expect(convertToDiscordMarkdown(input)).toBe(input);
  });
});

// ---------------------------------------------------------------------------
// renderForPlatform — the centralization chokepoint
// ---------------------------------------------------------------------------
describe("renderForPlatform", () => {
  it("routes through the discord converter (masked link → bare)", () => {
    expect(renderForPlatform("[GAIA](https://heygaia.io)", "discord")).toBe(
      "GAIA (https://heygaia.io)",
    );
  });

  it("routes through the slack converter (**bold** → *bold*, link → <url|label>)", () => {
    const slack = renderForPlatform("**hi** [GAIA](https://x.com)", "slack");
    expect(slack).toContain("*hi*");
    expect(slack).toContain("<https://x.com|GAIA>");
  });

  it("routes through the telegram converter (**bold** → <b>)", () => {
    expect(renderForPlatform("**hi**", "telegram")).toBe("<b>hi</b>");
  });

  it("routes through the whatsapp converter (link → label (url))", () => {
    expect(renderForPlatform("[GAIA](https://x.com)", "whatsapp")).toBe(
      "GAIA (https://x.com)",
    );
  });

  it("produces output identical to the platform's converter", () => {
    const text = "**Heading**\n[link](https://x.com)";
    expect(renderForPlatform(text, "slack")).toBe(convertToSlackMrkdwn(text));
    expect(renderForPlatform(text, "whatsapp")).toBe(
      convertToWhatsAppMarkdown(text),
    );
  });
});

// ---------------------------------------------------------------------------
// buildAuthLinkMessage — the single canonical auth prompt
// ---------------------------------------------------------------------------
describe("buildAuthLinkMessage", () => {
  it("includes the auth URL verbatim so it stays copy-pasteable", () => {
    // Underscores in the token must survive (real auth tokens contain them).
    const url = "https://auth.gaia.com/link?token=ab_cd_ef";
    const msg = buildAuthLinkMessage(url);
    expect(msg).toContain(url);
    expect(msg).toContain("Link your account to GAIA");
  });

  it("returns one canonical message regardless of caller", () => {
    // Regression guard for 'hi vs /auth showed different text': a single
    // builder means the /auth command and the chat auth-prompt cannot diverge.
    expect(buildAuthLinkMessage("https://x")).toBe(
      buildAuthLinkMessage("https://x"),
    );
  });
});

// ---------------------------------------------------------------------------
// buildPlanRequiredMessage — the single canonical upgrade prompt
// ---------------------------------------------------------------------------
describe("buildPlanRequiredMessage", () => {
  it("names the plan and shows the pricing URL bare so it stays linkable", () => {
    const url = "https://gaia.com/pricing";
    const msg = buildPlanRequiredMessage(url);
    expect(msg).toContain(url);
    expect(msg).toContain("Pro");
    expect(msg).not.toContain("](");
  });
});

// ---------------------------------------------------------------------------
// formatBotError
// ---------------------------------------------------------------------------
describe("formatBotError", () => {
  // Suppress console.error for the generic error fallback tests
  const consoleSpy = vi.spyOn(console, "error").mockImplementation(() => {
    /* silence console.error output in tests */
  });

  const UNAVAILABLE =
    "GAIA is having trouble right now. Try again in a minute.";

  it.each([
    ["an unauthorized call", new GaiaApiError("Unauthorized", 401)],
    ["a missing resource", { response: { status: 404 }, message: "Not found" }],
    ["a timeout", new Error("Request timed out")],
    [
      "a lost connection",
      new Error("Connection lost before receiving a response"),
    ],
    ["a refused connection", new Error("ECONNREFUSED")],
    ["a reset socket", new Error("ECONNRESET")],
    ["a hung-up socket", new Error("socket hang up")],
    [
      "maintenance",
      {
        response: {
          status: 503,
          data: { code: "MAINTENANCE", message: "GAIA is being upgraded." },
        },
      },
    ],
    [
      "the burst limit, which carries no code",
      {
        response: {
          status: 429,
          data: {
            message:
              "Rate limit exceeded. Please wait before sending more messages.",
          },
        },
      },
    ],
    ["an unknown failure", new Error("some random failure")],
    ["a thrown non-Error", "just a string"],
  ])("answers %s with the one fixed line", (_case, err) => {
    expect(formatBotError(err)).toBe(UNAVAILABLE);
  });

  it("keeps a usage wall's own reason, since waiting a minute never gets past it", () => {
    const err = {
      response: {
        status: 429,
        data: {
          code: "rate_limit_exceeded",
          feature: "chat_messages",
          message:
            "You've used today's AI usage allowance. Upgrade to Pro for higher limits.",
          plan_required: "pro",
        },
      },
    };

    expect(formatBotError(err)).toBe(
      "You've used today's AI usage allowance. Upgrade to Pro for higher limits.",
    );
  });

  it("asks an unlinked account to send /auth", () => {
    const err = {
      response: {
        status: 401,
        data: { code: "BOT_ACCOUNT_NOT_LINKED", message: "not linked" },
      },
    };

    expect(formatBotError(err, "telegram")).toBe(
      "🔗 Your Telegram account isn't linked to GAIA yet. Send /auth to link it.",
    );
  });

  it("preserves underscores in URLs while stripping prose _italics_ for iMessage", () => {
    const out = convertToImessageText(
      "Check [this _draft_](https://example.com/_draft_/file_a) and _note_.",
    );
    expect(out).toBe(
      "Check this draft (https://example.com/_draft_/file_a) and note.",
    );
    expect(convertToImessageText("*see https://example.com/path*")).toBe(
      "see https://example.com/path",
    );
    expect(
      convertToImessageText("_see https://example.com/_draft_/file_"),
    ).toBe("see https://example.com/_draft_/file");
  });

  it("keeps an emphasis character that ends a markdown link's destination", () => {
    expect(
      convertToImessageText("*see [docs](https://example.com/path*)*"),
    ).toBe("see docs (https://example.com/path*)");
    expect(
      convertToImessageText("_see [docs](https://example.com/file_)_"),
    ).toBe("see docs (https://example.com/file_)");
  });

  afterAll(() => {
    consoleSpy.mockRestore();
  });
});

describe("text with a very long run of one character", () => {
  const withinASecond = (run: () => void): void => {
    const started = performance.now();
    run();
    expect(performance.now() - started).toBeLessThan(1000);
  };

  it("does not hold up the bot while blank lines are formatted", () => {
    withinASecond(() => convertToTelegramHtml("\n".repeat(100_000)));
  });

  it("does not hold up the bot on a code block that never closes", () => {
    for (const run of ["a", " "])
      withinASecond(() =>
        convertToTelegramHtml(`\`\`\`${run.repeat(100_000)}`),
      );
  });

  it("does not hold up the bot while tags are stripped", () => {
    withinASecond(() => htmlToPlainText("<".repeat(100_000)));
  });

  it("keeps the indent of a nested bullet after a blank line", () => {
    expect(convertToTelegramHtml("- a\n\n  - b")).toBe("• a\n\n  • b");
  });
});
