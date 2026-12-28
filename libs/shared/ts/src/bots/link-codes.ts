/**
 * One-tap onboarding link codes.
 *
 * The web mints a code at the platform-pick step and the user carries it to the
 * bot — invisibly as a Telegram `?start=<code>` payload, visibly as a trailing
 * ` #<code>` on the WhatsApp/iMessage message they send. A code alone links
 * nothing: anyone can send one in a link, so the bot names the account it is for
 * and links only when the sender answers yes. The API holds the waiting offer.
 * Linking sends GAIA's whole first contact, so nobody has to type `/auth`.
 *
 * Parsing, asking and redemption live here, not per adapter: three platforms accepting
 * three slightly different code shapes is how one of them silently stops
 * matching.
 */

import type {
  OfferLinkCodeResponse,
  RedeemLinkCodeResponse,
} from "../api/generated";
import { LINKED_ACCOUNTS_SETTINGS_PATH } from "../constants/routes";
import { GaiaApiError } from "./api";
import type {
  LinkCodeFailure,
  LinkCodeSender,
  ParsedLinkCode,
} from "./link-codes.types";
import type { MessageTarget } from "./types";
import { recordBotFailure } from "./utils/failure-reasons";
import { hashLogIdentifier } from "./utils/logger";
import { wideLog, withWideEvent } from "./utils/wide-events";

/**
 * Exact code width. `secrets.token_urlsafe(PLATFORM_LINK_CODE_BYTES)` with 16
 * bytes is always 22 urlsafe-base64 characters — see
 * `PLATFORM_LINK_CODE_BYTES` in `apps/api/app/constants/auth.py`, which must
 * change in the same commit as this.
 */
export const LINK_CODE_LENGTH = 22;

/**
 * Mirrors `LINK_CONFLICT_ACCOUNT_HAS_OTHER` in
 * `apps/api/app/constants/platform_links.py`, which must change with this.
 */
const LINK_CONFLICT_ACCOUNT_HAS_OTHER = "account_has_other_platform_account";

/**
 * A trailing `#<code>` and nothing after it. Anchored and length-exact so a
 * real hashtag never matches: `#launch` is 6 characters, and the alphabet is
 * the urlsafe-base64 one the API mints from.
 */
const TRAILING_LINK_CODE = new RegExp(
  `\\s*#([A-Za-z0-9_-]{${LINK_CODE_LENGTH}})\\s*$`,
);

/** Splits a trailing ` #<code>` off a message, or null when there isn't one. */
export function parseTrailingLinkCode(message: string): ParsedLinkCode | null {
  const match = TRAILING_LINK_CODE.exec(message);
  if (!match) return null;
  return { code: match[1], text: message.slice(0, match.index).trim() };
}

/** A whole message that answers the question, and nothing else: "yes, and book it" is chat. */
const PLAIN_ANSWER = /^\s*(?:(yes|y)|no|n|cancel)\s*[.!]*\s*$/i;

/**
 * The WhatsApp/iMessage half of one-tap linking: the user's own first message carries the
 * code, so it must be offered and stripped before anything else looks at the text. A message
 * without a code may be the answer to an offer.
 *
 * Returns the text to continue through the normal chat flow, or null when GAIA already
 * replied or a linked sender's message was nothing but a stray code.
 */
export async function consumeInboundLinkCode(
  sender: LinkCodeSender,
  text: string,
): Promise<string | null> {
  const parsed = parseTrailingLinkCode(text);
  if (!parsed) return (await answerLinkOffer(sender, text)) ? null : text;

  // Only offer to a sender we know is unlinked: an already-linked one is re-sending the
  // prewritten message, and `unknown` is a failed check where offering would answer a real
  // message with "that link has expired". Both drop the code and pass through.
  if (
    (await sender.linkState()) === "unlinked" &&
    (await offerLinkCode(sender, parsed.code, parsed.text))
  ) {
    return null;
  }

  return parsed.text || null;
}

/** Telegram's half: `/start <code>` is only ever a code, so every outcome gets a reply. */
export async function openLinkCode(
  sender: LinkCodeSender,
  code: string,
): Promise<void> {
  if (
    (await sender.linkState()) === "linked" ||
    !(await offerLinkCode(sender, code))
  ) {
    await sender.target.send(
      "This chat is already connected to GAIA. Just send me a message.",
    );
  }
}

/**
 * Takes a plain yes or no as the answer to a waiting offer. False when the message is
 * ordinary chat: not a plain answer, from a linked sender, or with no offer waiting.
 * Only an unlinked sender's plain yes or no costs a request.
 */
export async function answerLinkOffer(
  sender: LinkCodeSender,
  text: string,
): Promise<boolean> {
  const answer = PLAIN_ANSWER.exec(text);
  if (!answer || !sender.target.isDm || sender.knownLinked()) return false;
  if ((await sender.linkState()) !== "unlinked") return false;
  return answer[1] ? redeemLinkOffer(sender) : declineLinkOffer(sender);
}

/** The settings page is the way back for everyone: someone still in onboarding is sent there from it.
 * Sent when the code is stale, already used, the handle belongs elsewhere, or
 * the redemption broke on our side. */
export function buildLinkCodeFailureMessage(
  reason: LinkCodeFailure,
  frontendUrl: string,
): string {
  if (reason === "failed") {
    return (
      "**Something went wrong on our end**\n\n" +
      "Nothing to fix on your side. Tap the link again in a moment.\n" +
      `${frontendUrl}${LINKED_ACCOUNTS_SETTINGS_PATH}`
    );
  }
  if (reason === "plan") {
    return (
      "**This platform is part of GAIA Pro**\n\n" +
      "Subscribe and tap the link again.\n" +
      `${frontendUrl}/pricing`
    );
  }
  if (reason === "account-has-other") {
    return (
      "**Your account already has a different account connected here**\n\n" +
      "Disconnect the one you have in settings, then tap the link again.\n" +
      `${frontendUrl}${LINKED_ACCOUNTS_SETTINGS_PATH}`
    );
  }
  if (reason === "conflict") {
    return (
      "**This account is already connected to someone else**\n\n" +
      "Disconnect it from the other GAIA account first, then try again.\n" +
      `${frontendUrl}${LINKED_ACCOUNTS_SETTINGS_PATH}`
    );
  }
  return (
    "**That link has expired**\n\n" +
    "Head back to GAIA and pick your platform again. It only takes a tap.\n" +
    `${frontendUrl}${LINKED_ACCOUNTS_SETTINGS_PATH}`
  );
}

/**
 * Reads the API's stated reason. A 409 covers two opposite conflicts, and a 429
 * means "needs Pro" only when it says so — a real rate limit there would
 * otherwise tell people to subscribe over a limit they just have to wait out.
 *
 * Anything else — a 500, a timeout, a socket that hung up — is ours, and is
 * told as such rather than dressed up as an expired code the user would go and
 * re-mint for nothing.
 */
function classifyLinkFailure(error: unknown): LinkCodeFailure {
  if (!(error instanceof GaiaApiError)) return "failed";
  if (error.status === 429) {
    return error.reason.plan_required ? "plan" : "expired";
  }
  if (error.status === 409) {
    return error.reason.code === LINK_CONFLICT_ACCOUNT_HAS_OTHER
      ? "account-has-other"
      : "conflict";
  }
  if (error.status === 400) return "expired";
  return "failed";
}

/**
 * Presents `code` and asks the sender to confirm the account it names; links nothing.
 * `firstMessage` is their real opening turn (prefill minus code), kept by the API for the link.
 *
 * Returns false when the sender is already linked, else true after replying — with the
 * question, or with why the code cannot be used.
 */
async function offerLinkCode(
  sender: LinkCodeSender,
  code: string,
  firstMessage?: string,
): Promise<boolean> {
  const { gaia, target } = sender;
  return withWideEvent("link_code_offer", linkEventFields(target), async () => {
    // An answer in a group could come from anyone, and linking is for one person's chat.
    if (!target.isDm) {
      wideLog.set({ link_result: "rejected", reason: "group_chat" });
      await target.send(
        "I can only link a private chat. Open a direct chat with me and tap the link there.",
      );
      return true;
    }
    let offer: OfferLinkCodeResponse;
    try {
      offer = await gaia.offerLinkCode(
        target.platform,
        target.userId,
        code,
        target.profile,
        firstMessage,
      );
    } catch (error: unknown) {
      await answerLinkFailure(sender, error);
      return true;
    }
    if (offer.account_email === null) {
      wideLog.set({ link_result: "already_linked" });
      return false;
    }
    wideLog.set({ link_result: "offered" });
    await target.send(
      `Link this chat to the GAIA account ${offer.account_email}?\n\n` +
        "Reply YES to link or NO to cancel. If you didn't ask for this, reply NO.",
    );
    return true;
  });
}

/**
 * Links the account the sender said yes to. On success the API delivers GAIA's first contact
 * itself via the outbound queue (no model turn) and this sends nothing — unless that delivery
 * failed, in which case the API hands the bubbles back for this to send.
 *
 * Returns false when no offer was waiting, else true after linking or answering the failure
 * (never a stack trace or silence, never rethrown).
 */
async function redeemLinkOffer(sender: LinkCodeSender): Promise<boolean> {
  const { gaia, target } = sender;
  return withWideEvent(
    "link_code_redemption",
    linkEventFields(target),
    async () => {
      let redeemed: RedeemLinkCodeResponse;
      try {
        redeemed = await gaia.redeemLinkCode(target.platform, target.userId);
      } catch (error: unknown) {
        if (error instanceof GaiaApiError && error.status === 404) {
          wideLog.set({ link_result: "no_offer" });
          return false;
        }
        await answerLinkFailure(sender, error);
        return true;
      }
      wideLog.audit("platform_linked_via_code", {
        user_hash: hashLogIdentifier(target.userId),
      });
      wideLog.set({
        link_result: "linked",
        first_contact_sent_by_bot: !redeemed.delivered,
      });
      // The outbound publish is never retried, so bubbles the queue refused
      // are sent from here or not at all — and the one message a new user is
      // guaranteed to read is the whole point of the link.
      if (!redeemed.delivered) {
        await sendFirstContact(target, redeemed.first_contact);
      }
      return true;
    },
  );
}

/** Drops the offer the sender said no to; false when none was waiting. */
async function declineLinkOffer(sender: LinkCodeSender): Promise<boolean> {
  const { gaia, target } = sender;
  return withWideEvent(
    "link_code_decline",
    linkEventFields(target),
    async () => {
      let declined: boolean;
      try {
        ({ declined } = await gaia.declineLinkCode(
          target.platform,
          target.userId,
        ));
      } catch (error: unknown) {
        recordBotFailure("link_offer_decline_failed", error);
        await target.send(
          "Something went wrong on our end. Nothing was linked. Reply NO again in a moment.",
        );
        return true;
      }
      wideLog.set({ link_result: declined ? "declined" : "no_offer" });
      if (declined) await target.send("Okay, I won't link this chat.");
      return declined;
    },
  );
}

function linkEventFields(target: MessageTarget) {
  return {
    platform: target.platform,
    component: "link-codes",
    user_hash: hashLogIdentifier(target.userId),
  };
}

/**
 * Sends the first contact the API handed back. The account is linked whatever
 * happens here, so a send that fails is recorded on the event, never answered
 * with a failure message that would tell the user the link did not work.
 */
async function sendFirstContact(
  target: MessageTarget,
  bubbles: string[],
): Promise<void> {
  let sent = 0;
  try {
    for (const bubble of bubbles) {
      await target.send(bubble);
      sent += 1;
    }
  } catch (error: unknown) {
    recordBotFailure("link_first_contact_undelivered", error, {
      bubbles: bubbles.length,
    });
  } finally {
    wideLog.set({ first_contact_sent: sent });
  }
}

/** Answers a code the API refused or that broke on our side; never rethrows. */
async function answerLinkFailure(
  { gaia, target }: LinkCodeSender,
  error: unknown,
): Promise<void> {
  const reason = classifyLinkFailure(error);
  // "rejected" is a refusal the user caused; ours is its own result, so a
  // dashboard cannot read our outage as people presenting bad codes.
  wideLog.set({
    link_result: reason === "failed" ? "failed" : "rejected",
    reason,
  });
  if (reason === "failed") {
    // Nothing is rethrown: the adapters' last-resort handlers only log,
    // so a propagated error answered the user's first-ever message with
    // silence. The failure is recorded here instead.
    wideLog.error(
      "platform_link_code_failed",
      { user_hash: hashLogIdentifier(target.userId) },
      error,
    );
  } else {
    wideLog.audit("platform_link_code_rejected", {
      user_hash: hashLogIdentifier(target.userId),
      reason,
    });
  }
  await target.send(buildLinkCodeFailureMessage(reason, gaia.getFrontendUrl()));
}
