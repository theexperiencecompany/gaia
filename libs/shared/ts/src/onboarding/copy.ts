import type { BotPlatform } from "../constants/platforms";

// ── Stage copy ────────────────────────────────────────────────────────────────

const WEB_COST_LINE =
  "A person doing all this costs a salary. I cost about a dollar a day.";
/** The app's prices are the store's, in the buyer's own money, so its words name none. */
export const APP_COST_LINE =
  "A person doing all this costs a salary. I cost a lot less.";

export function paymentIntroLines(
  firstName: string | undefined,
  costLine = WEB_COST_LINE,
): string[] {
  return [
    firstName
      ? `So ${firstName}, quick thing before we go on. I'm not an app you're buying, I'm someone you're hiring.`
      : "Quick thing before we go on. I'm not an app you're buying, I'm someone you're hiring.",
    costLine,
    "So, monthly or yearly?",
  ];
}

export const ANSWERS_SAVE_FAILED_MESSAGE =
  "Hmm, I couldn't save your answers. Check your connection and try again.";
export const ANSWERS_SAVING_LABEL = "Saving your answers";

export const FINISHING_MESSAGE = "One sec, starting our first chat…";
export const FINISH_FAILED_MESSAGE =
  "Hmm, I couldn't finish setting up our chat. Mind trying again?";
export const FINISH_CTA_LABEL = "Start chatting";
export const FINISH_RETRY_LABEL = "Try again";

export const ANSWERS_SAVED_LINE =
  "That's everything I need, and your answers are saved.";

/** The phone's last question. Yes opens the system's own prompt, which it shows only once. */
export const REACH_LINE =
  "Can I reach you on this phone? I'll only buzz when something's done, due, or needs you.";
export const REACH_YES_LABEL = "Yes, reach me";
export const REACH_NO_LABEL = "Not now";

/** Said in an app that sells no plans: on Android, or before the App Store has them. */
export const PLANS_SOON_LINES = [
  ANSWERS_SAVED_LINE,
  "Plans aren't in the app yet, so I can't start work for you here today.",
];
export const STILL_NO_PLAN_MESSAGE =
  "I looked again, and there's still no plan on this account.";
export const STILL_SAVING_MESSAGE =
  "Still saving your answers. The connection's a bit slow, hang on.";
export const STILL_CHECKING_PLAN_MESSAGE =
  "Still checking your plan. This is taking longer than usual.";
export const STILL_FINISHING_MESSAGE = "Still on it. Almost there.";
export const PLAN_CHECK_FAILED_MESSAGE =
  "Hmm, I couldn't check your plan. Check your connection and try again.";

/** The first words after the receipt. Static: no LLM call anywhere in onboarding. */
export const PLATFORM_INTRO_LINES = [
  "Last thing! Which app do you basically live in?",
  "That's where I'll be. Send me anything from anywhere, one text and it's handled. And if something needs you, I'll text you first.",
];

/** What to do in the app the deep link opened, so the link lands. */
export const AWAITING_LINK_LINES: Record<BotPlatform, string> = {
  telegram: "Tap Start in Telegram and I'll pick it up here.",
  whatsapp:
    "Send the message that just opened in WhatsApp and I'll pick it up here.",
  imessage: "Send that text from your iPhone and I'll pick it up here.",
  slack: "Finish connecting in Slack and I'll pick it up here.",
  discord: "Finish connecting in Discord and I'll pick it up here.",
};
export const AWAITING_LINK_SKIP_LABEL = "Skip for now";
export const AWAITING_LINK_OTHER_APP_LABEL = "Use another app";
