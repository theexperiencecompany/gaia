/**
 * One-tap onboarding link codes.
 *
 * These pin the two things that break silently in production: the trailing
 * `#<code>` regex (too loose and it eats a real hashtag; too tight and linking
 * never fires) and the unlinked-vs-linked branching that decides whether a
 * offer is made at all, and that nothing links without a yes.
 */

import type {
  LinkCodeSender,
  LinkState,
  MessageTarget,
  PlatformName,
} from "@gaia/shared/bots";
import {
  answerLinkOffer,
  buildLinkCodeFailureMessage,
  consumeInboundLinkCode,
  GaiaApiError,
  GaiaClient,
  LINK_CODE_LENGTH,
  openLinkCode,
  parseTrailingLinkCode,
  renderForPlatform,
} from "@gaia/shared/bots";
import { describe, expect, it, vi } from "vitest";
import { captureBotEvents } from "./helpers/capture-bot-event";

/** A real-shaped code: 22 urlsafe-base64 characters. */
const CODE = "Ab3-_xY9zQ1234567890wE";
const FIRST_MESSAGE =
  "Hi! I'm a founder. I could use help with my inbox. Who are you?";
const FRONTEND_URL = "https://gaia.test";
/** The bubbles the API hands back when the outbound publish did not take them. */
const FIRST_CONTACT = [
  "Hey Aryan, I'm with you on Telegram now.",
  "From here, every morning your inbox comes sorted with replies drafted.",
  "That starts with your inbox, which I can't see yet.",
];

const EMAIL = "di***@example.com";
const QUESTION =
  `Link this chat to the GAIA account ${EMAIL}?\n\n` +
  "Reply YES to link or NO to cancel. If you didn't ask for this, reply NO.";

/** An unlinked person in a private chat, with an API that has their offer waiting. */
function setup(overrides: { state?: LinkState; known?: boolean } = {}) {
  const sent: string[] = [];
  const target = {
    platform: "whatsapp",
    userId: "WA1",
    isDm: true,
    send: vi.fn(async (text: string) => {
      sent.push(text);
      return { id: "1", edit: async () => undefined };
    }),
  } as unknown as MessageTarget;
  const api = {
    offerLinkCode: vi.fn(
      async (): Promise<{ account_email: string | null }> => ({
        account_email: EMAIL,
      }),
    ),
    // The API delivers GAIA's first contact itself, so the bot owes nothing.
    redeemLinkCode: vi.fn(async () => ({
      linked: true,
      delivered: true,
      first_contact: [] as string[],
    })),
    declineLinkCode: vi.fn(async () => ({ declined: true })),
  };
  const linkState = vi.fn(async () => overrides.state ?? "unlinked");
  const sender: LinkCodeSender = {
    gaia: {
      ...api,
      getFrontendUrl: () => FRONTEND_URL,
    } as unknown as GaiaClient,
    target,
    linkState,
    knownLinked: () => overrides.known ?? false,
  };
  return { sender, target, sent, linkState, ...api };
}

describe("parseTrailingLinkCode", () => {
  it("splits the code off the end and trims the separator", () => {
    expect(parseTrailingLinkCode(`${FIRST_MESSAGE} #${CODE}`)).toEqual({
      code: CODE,
      text: FIRST_MESSAGE,
    });
  });

  it("tolerates trailing whitespace after the code", () => {
    expect(parseTrailingLinkCode(`hello #${CODE}  `)).toEqual({
      code: CODE,
      text: "hello",
    });
  });

  it("matches a message that is only a code", () => {
    expect(parseTrailingLinkCode(`#${CODE}`)).toEqual({ code: CODE, text: "" });
  });

  it("does not match a real hashtag", () => {
    expect(parseTrailingLinkCode("shipping today #launch")).toBeNull();
    expect(parseTrailingLinkCode("#todo remind me to call mum")).toBeNull();
  });

  it("does not match a token of the wrong length", () => {
    expect(parseTrailingLinkCode(`hi #${CODE.slice(0, -1)}`)).toBeNull();
    expect(parseTrailingLinkCode(`hi #${CODE}x`)).toBeNull();
  });

  it("does not match a token outside the code alphabet", () => {
    expect(
      parseTrailingLinkCode(`hi #${"a".repeat(LINK_CODE_LENGTH - 1)}!`),
    ).toBeNull();
  });

  it("only matches at the end of the message", () => {
    expect(parseTrailingLinkCode(`#${CODE} and then some`)).toBeNull();
  });

  it("returns null when there is no code at all", () => {
    expect(parseTrailingLinkCode(FIRST_MESSAGE)).toBeNull();
  });
});

describe("consumeInboundLinkCode", () => {
  it("asks before linking: a code alone names the account and links nothing", async () => {
    const { sender, sent, offerLinkCode, redeemLinkCode } = setup();

    const result = await consumeInboundLinkCode(
      sender,
      `${FIRST_MESSAGE} #${CODE}`,
    );

    expect(result).toBeNull();
    // The wa.me prefill is editable, so the text travels as their real opening turn.
    expect(offerLinkCode).toHaveBeenCalledExactlyOnceWith(
      "whatsapp",
      "WA1",
      CODE,
      undefined,
      FIRST_MESSAGE,
    );
    expect(sent).toEqual([QUESTION]);
    expect(redeemLinkCode).not.toHaveBeenCalled();
  });

  it("passes a codeless message straight through and never calls the API", async () => {
    const { sender, sent, linkState, offerLinkCode } = setup();

    await expect(
      consumeInboundLinkCode(sender, "what's on my calendar?"),
    ).resolves.toBe("what's on my calendar?");

    expect(linkState).not.toHaveBeenCalled();
    expect(offerLinkCode).not.toHaveBeenCalled();
    expect(sent).toEqual([]);
  });

  // Backtracking over the spaces froze the whole bot for seconds.
  it("reads a very long run of spaces without stalling the bot", async () => {
    const { sender } = setup();
    const message = `no${" ".repeat(65_536)}x`;
    const started = performance.now();

    await expect(consumeInboundLinkCode(sender, message)).resolves.toBe(
      message,
    );

    expect(performance.now() - started).toBeLessThan(500);
  });

  it("links on the yes that follows, leaving no turn to run", async () => {
    const { sender, sent, redeemLinkCode } = setup();

    await expect(consumeInboundLinkCode(sender, "YES")).resolves.toBeNull();

    expect(redeemLinkCode).toHaveBeenCalledExactlyOnceWith("whatsapp", "WA1");
    expect(sent).toEqual([]);
  });

  it("chats a yes that answers nothing", async () => {
    const { sender, redeemLinkCode } = setup();
    redeemLinkCode.mockRejectedValue(new GaiaApiError("API error: 404", 404));

    await expect(consumeInboundLinkCode(sender, "yes")).resolves.toBe("yes");
  });

  // A failed check used to read as "unlinked", which answered a real message
  // with "that link has expired".
  it.each(["linked", "unknown"] as const)(
    "strips a stray code from a sender whose link state is %s",
    async (state) => {
      const { sender, sent, offerLinkCode } = setup({ state });

      await expect(
        consumeInboundLinkCode(sender, `remind me tomorrow #${CODE}`),
      ).resolves.toBe("remind me tomorrow");
      await expect(
        consumeInboundLinkCode(sender, `#${CODE}`),
      ).resolves.toBeNull();

      expect(offerLinkCode).not.toHaveBeenCalled();
      expect(sent).toEqual([]);
    },
  );

  it("chats the message when the API says the sender is already linked", async () => {
    const { sender, sent, offerLinkCode } = setup();
    offerLinkCode.mockResolvedValue({ account_email: null });

    await expect(
      consumeInboundLinkCode(sender, `remind me tomorrow #${CODE}`),
    ).resolves.toBe("remind me tomorrow");

    expect(sent).toEqual([]);
  });

  it("stops the turn when the code is refused", async () => {
    const { sender, sent, offerLinkCode } = setup();
    offerLinkCode.mockRejectedValue(new GaiaApiError("API error: 409", 409));

    await expect(
      consumeInboundLinkCode(sender, `${FIRST_MESSAGE} #${CODE}`),
    ).resolves.toBeNull();

    expect(sent).toEqual([
      buildLinkCodeFailureMessage("conflict", FRONTEND_URL),
    ]);
  });
});

describe("openLinkCode", () => {
  it("asks about the account the code names, with the sender's profile", async () => {
    const { sender, sent, target, offerLinkCode, redeemLinkCode } = setup();
    target.profile = { username: "tg_user" };

    await openLinkCode(sender, CODE);

    // A deep link is a tap, not a message: no opening turn is invented.
    expect(offerLinkCode).toHaveBeenCalledExactlyOnceWith(
      "whatsapp",
      "WA1",
      CODE,
      { username: "tg_user" },
      undefined,
    );
    expect(sent).toEqual([QUESTION]);
    expect(redeemLinkCode).not.toHaveBeenCalled();
  });

  it("offers when the link check failed: the tap still gets its answer", async () => {
    const { sender, sent } = setup({ state: "unknown" });

    await openLinkCode(sender, CODE);

    expect(sent).toEqual([QUESTION]);
  });

  it("tells a linked sender so, whoever noticed", async () => {
    const seen = setup({ state: "linked" });
    const told = setup();
    told.offerLinkCode.mockResolvedValue({ account_email: null });

    await openLinkCode(seen.sender, CODE);
    await openLinkCode(told.sender, CODE);

    expect(seen.offerLinkCode).not.toHaveBeenCalled();
    expect(seen.sent).toEqual([
      "This chat is already connected to GAIA. Just send me a message.",
    ]);
    expect(told.sent).toEqual(seen.sent);
  });

  it("never links a group: it sends the person to a private chat", async () => {
    const { sender, sent, target, offerLinkCode } = setup();
    target.isDm = false;

    await openLinkCode(sender, CODE);

    expect(offerLinkCode).not.toHaveBeenCalled();
    expect(sent).toEqual([
      "I can only link a private chat. Open a direct chat with me and tap the link there.",
    ]);
  });

  it.each([
    ["an expired code", new GaiaApiError("400", 400), "expired"],
    ["a chat linked elsewhere", new GaiaApiError("409", 409), "conflict"],
    [
      "an account holding another handle",
      new GaiaApiError("409", 409, {
        code: "account_has_other_platform_account",
      }),
      "account-has-other",
    ],
    [
      "a free user on a paid platform",
      new GaiaApiError("429", 429, { plan_required: "pro" }),
      "plan",
    ],
    // A plain rate limit is something to wait out, never a Pro pitch.
    ["a plain rate limit", new GaiaApiError("429", 429), "expired"],
    // The adapters only log a thrown error, so rethrowing would be silence.
    ["an API blip", new GaiaApiError("500", 500), "failed"],
    ["a dropped socket", new Error("socket hang up"), "failed"],
  ] as const)(
    "explains %s instead of throwing",
    async (_case, error, reason) => {
      const { sender, sent, offerLinkCode } = setup();
      offerLinkCode.mockRejectedValue(error);

      await openLinkCode(sender, CODE);

      expect(sent).toEqual([buildLinkCodeFailureMessage(reason, FRONTEND_URL)]);
    },
  );

  it.each(["telegram", "whatsapp", "imessage"] satisfies PlatformName[])(
    "keeps the masked email readable once rendered for %s",
    async (platform) => {
      const { sender, sent } = setup();

      await openLinkCode(sender, CODE);

      expect(renderForPlatform(sent[0], platform)).toContain(EMAIL);
    },
  );
});

describe("answerLinkOffer", () => {
  it.each(["yes", "YES", " Yes. ", "y", "yes!"])(
    "links on %j",
    async (text) => {
      const { sender, sent, redeemLinkCode, declineLinkCode } = setup();

      await expect(answerLinkOffer(sender, text)).resolves.toBe(true);

      expect(redeemLinkCode).toHaveBeenCalledExactlyOnceWith("whatsapp", "WA1");
      expect(declineLinkCode).not.toHaveBeenCalled();
      expect(sent).toEqual([]);
    },
  );

  it.each(["no", "NO", "n", "Cancel", "no."])(
    "declines on %j",
    async (text) => {
      const { sender, sent, redeemLinkCode, declineLinkCode } = setup();

      await expect(answerLinkOffer(sender, text)).resolves.toBe(true);

      expect(declineLinkCode).toHaveBeenCalledExactlyOnceWith(
        "whatsapp",
        "WA1",
      );
      expect(redeemLinkCode).not.toHaveBeenCalled();
      expect(sent).toEqual(["Okay, I won't link this chat."]);
    },
  );

  it.each(["yes please book it", "no idea", "yesterday", "ok", "", "/yes"])(
    "leaves %j to the chat without a request",
    async (text) => {
      const { sender, linkState, redeemLinkCode, declineLinkCode } = setup();

      await expect(answerLinkOffer(sender, text)).resolves.toBe(false);

      expect(linkState).not.toHaveBeenCalled();
      expect(redeemLinkCode).not.toHaveBeenCalled();
      expect(declineLinkCode).not.toHaveBeenCalled();
    },
  );

  it("costs a known-linked sender's yes no request", async () => {
    const { sender, linkState, redeemLinkCode } = setup({ known: true });

    await expect(answerLinkOffer(sender, "yes")).resolves.toBe(false);

    expect(linkState).not.toHaveBeenCalled();
    expect(redeemLinkCode).not.toHaveBeenCalled();
  });

  it("ignores a yes said in a group", async () => {
    const { sender, target, linkState } = setup();
    target.isDm = false;

    await expect(answerLinkOffer(sender, "yes")).resolves.toBe(false);

    expect(linkState).not.toHaveBeenCalled();
  });

  it.each(["linked", "unknown"] as const)(
    "links nothing for a sender whose link state is %s",
    async (state) => {
      const { sender, redeemLinkCode } = setup({ state });

      await expect(answerLinkOffer(sender, "yes")).resolves.toBe(false);

      expect(redeemLinkCode).not.toHaveBeenCalled();
    },
  );

  it("treats a yes or no with nothing waiting as chat", async () => {
    const { sender, sent, redeemLinkCode, declineLinkCode } = setup();
    redeemLinkCode.mockRejectedValue(new GaiaApiError("API error: 404", 404));
    declineLinkCode.mockResolvedValue({ declined: false });

    await expect(answerLinkOffer(sender, "yes")).resolves.toBe(false);
    await expect(answerLinkOffer(sender, "no")).resolves.toBe(false);

    expect(sent).toEqual([]);
  });

  it("explains a code that died between the question and the yes", async () => {
    const { sender, sent, redeemLinkCode } = setup();
    redeemLinkCode.mockRejectedValue(new GaiaApiError("API error: 400", 400));

    await expect(answerLinkOffer(sender, "yes")).resolves.toBe(true);

    expect(sent).toEqual([
      buildLinkCodeFailureMessage("expired", FRONTEND_URL),
    ]);
  });

  it("says a no did not go through when the API fails", async () => {
    const { sender, sent, declineLinkCode } = setup();
    declineLinkCode.mockRejectedValue(new GaiaApiError("API error: 500", 500));

    await expect(answerLinkOffer(sender, "no")).resolves.toBe(true);

    expect(sent).toEqual([
      "Something went wrong on our end. Nothing was linked. Reply NO again in a moment.",
    ]);
  });

  it("sends the first contact itself when the queue did not take it", async () => {
    // Nothing retries the API's outbound publish, so a bot that ignores this
    // leaves the user on a freshly linked platform that never said a word.
    const { sender, sent, redeemLinkCode } = setup();
    redeemLinkCode.mockResolvedValue({
      linked: true,
      delivered: false,
      first_contact: FIRST_CONTACT,
    });

    await expect(answerLinkOffer(sender, "yes")).resolves.toBe(true);

    expect(sent).toEqual(FIRST_CONTACT);
  });

  it("never tells a user whose link succeeded that it failed when the first contact does not send", async () => {
    const { sender, sent, target, redeemLinkCode } = setup();
    redeemLinkCode.mockResolvedValue({
      linked: true,
      delivered: false,
      first_contact: FIRST_CONTACT,
    });
    const blocked = Object.assign(
      new Error("Forbidden: bot was blocked by the user"),
      { name: "GrammyError", error_code: 403 },
    );
    vi.mocked(target.send)
      .mockImplementationOnce(async (text: string) => {
        sent.push(text);
        return { id: "1", edit: async () => undefined };
      })
      .mockRejectedValueOnce(blocked);

    let result: boolean | undefined;
    const [event] = await captureBotEvents("link_code_redemption", async () => {
      result = await answerLinkOffer(sender, "yes");
    });

    expect(result).toBe(true);
    expect(sent).toEqual([FIRST_CONTACT[0]]);
    expect(event).toMatchObject({
      link_result: "linked",
      outcome: "failed",
      reason: "destination_blocked",
      first_contact_sent: 1,
    });
    expect(event.errors).toEqual([
      expect.objectContaining({ msg: "link_first_contact_undelivered" }),
    ]);
  });
});

describe("buildLinkCodeFailureMessage", () => {
  it.each(["expired", "account-has-other", "conflict", "failed"] as const)(
    "sends a %s user to Linked Accounts, the one page that leads back",
    (reason) => {
      expect(buildLinkCodeFailureMessage(reason, FRONTEND_URL)).toContain(
        `${FRONTEND_URL}/settings/linked-accounts`,
      );
    },
  );

  it("pitches Pro only for a paid platform, and blames someone else only for a conflict", () => {
    expect(buildLinkCodeFailureMessage("plan", FRONTEND_URL)).toContain(
      `${FRONTEND_URL}/pricing`,
    );
    expect(buildLinkCodeFailureMessage("expired", FRONTEND_URL)).not.toContain(
      "/pricing",
    );
    expect(
      buildLinkCodeFailureMessage("account-has-other", FRONTEND_URL),
    ).not.toContain("someone else");
    expect(buildLinkCodeFailureMessage("conflict", FRONTEND_URL)).toContain(
      "someone else",
    );
  });
});

/** The API refuses a link request whose headers do not name the account in its body. */
describe("GaiaClient link requests", () => {
  const HEADERS = {
    "X-Bot-API-Key": "bot-key",
    "X-Bot-Platform": "telegram",
    "X-Bot-Platform-User-Id": "TG42",
  };

  function clientPosting(data: unknown) {
    const gaia = new GaiaClient(
      "http://gaia.test",
      "bot-key",
      "http://web.test",
    );
    const post = vi.fn(async (..._args: unknown[]) => ({ data }));
    (gaia as unknown as { client: unknown }).client = { post };
    return { gaia, post };
  }

  it("names the account when asking for a link token", async () => {
    const { gaia, post } = clientPosting({
      token: "tok",
      auth_url: "https://gaia.test/link",
    });

    await expect(gaia.createLinkToken("telegram", "TG42")).resolves.toEqual({
      token: "tok",
      authUrl: "https://gaia.test/link",
    });

    expect(post).toHaveBeenCalledExactlyOnceWith(
      "/api/v1/bot/create-link-token",
      { platform: "telegram", platform_user_id: "TG42" },
      { headers: HEADERS },
    );
  });

  it("names the account when offering a code, with only the details it has", async () => {
    const { gaia, post } = clientPosting({ account_email: EMAIL });

    await expect(
      gaia.offerLinkCode(
        "telegram",
        "TG42",
        CODE,
        { username: "dhruv", displayName: "Dhruv M" },
        "hi",
      ),
    ).resolves.toEqual({ account_email: EMAIL });
    await gaia.offerLinkCode("telegram", "TG42", CODE, undefined, "");

    const account = { platform: "telegram", platform_user_id: "TG42" };
    expect(post.mock.calls).toEqual([
      [
        "/api/v1/bot/offer-link-code",
        {
          ...account,
          code: CODE,
          username: "dhruv",
          display_name: "Dhruv M",
          first_message: "hi",
        },
        { headers: HEADERS },
      ],
      [
        "/api/v1/bot/offer-link-code",
        { ...account, code: CODE },
        { headers: HEADERS },
      ],
    ]);
  });

  it.each([
    ["redeemLinkCode", "/api/v1/bot/redeem-link-code"],
    ["declineLinkCode", "/api/v1/bot/decline-link-code"],
  ] as const)("names only the account in %s", async (method, route) => {
    const { gaia, post } = clientPosting({});

    await gaia[method]("telegram", "TG42");

    expect(post).toHaveBeenCalledExactlyOnceWith(
      route,
      { platform: "telegram", platform_user_id: "TG42" },
      { headers: HEADERS },
    );
  });
});
