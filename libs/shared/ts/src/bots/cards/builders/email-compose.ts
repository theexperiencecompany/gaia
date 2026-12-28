import type { EmailComposeData } from "../../../chat/types";
import { truncateText } from "../../../utils/formatters";
import { htmlToPlainText } from "../../utils/formatters";
import { type BotActionable, heldActionIds } from "../invoke";
import type { Card, CardAction, CardBlock, CardField } from "../types";

/** A draft as a bot receives it: with its Send action id. */
type BotEmailDraft = EmailComposeData &
  BotActionable<"send"> & { sent?: boolean };

const DRAFT_TITLE = "Draft ready";
const SENT_TITLE = "Email sent";
/** The reply does not repeat the draft, so the card holds it whole up to Slack's 3000-character section. */
const EMAIL_BODY_MAX = 2800;
const SEND_LABEL = "Send";
const OPEN_LABEL = "Open in Gmail";
/** The card is only shown once the draft exists in Gmail. */
const DRAFT_FOOTER = "Saved to your Gmail drafts";
/** Asking GAIA in chat is how a text-only platform's user sends it. */
const SEND_HINT = "To send it, reply and ask me to.";
const RECIPIENT_SEPARATOR = ", ";
/** Each draft is its own card, so its Send button is the card's only object. */
const DRAFT_OBJECT_KEY = "draft";

function draftFields(draft: BotEmailDraft): CardField[] {
  const fields: CardField[] = [
    { label: "To", value: draft.to.join(RECIPIENT_SEPARATOR) },
  ];
  if (draft.cc && draft.cc.length > 0) {
    fields.push({ label: "Cc", value: draft.cc.join(RECIPIENT_SEPARATOR) });
  }
  fields.push({ label: "Subject", value: draft.subject ?? "" });
  return fields;
}

function bodyText(draft: BotEmailDraft): string {
  const raw = draft.body ?? "";
  const body = draft.is_html ? htmlToPlainText(raw) : raw;
  return truncateText(body.trim(), EMAIL_BODY_MAX);
}

function draftActions(draft: BotEmailDraft): CardAction[] {
  const actions: CardAction[] = [];
  const actionId = draft.bot_actions?.send;
  if (actionId && !draft.sent) {
    actions.push({
      kind: "invoke",
      label: SEND_LABEL,
      actionId,
      objectKey: DRAFT_OBJECT_KEY,
      style: "primary",
    });
  }
  if (draft.open_url) {
    actions.push({ kind: "link", label: OPEN_LABEL, url: draft.open_url });
  }
  return actions;
}

function buildDraftCard(draft: BotEmailDraft): Card {
  const body = bodyText(draft);
  const blocks: CardBlock[] = [{ kind: "fields", fields: draftFields(draft) }];
  if (body) {
    blocks.push({ kind: "quote", markdown: body, collapsible: draft.sent });
  }
  return {
    title: draft.sent ? SENT_TITLE : DRAFT_TITLE,
    accent: "brand",
    status: draft.sent
      ? { label: "Sent", tone: "success" }
      : { label: "Draft", tone: "info" },
    blocks,
    actions: draftActions(draft),
    textHint: draft.sent ? undefined : SEND_HINT,
    footer: draft.sent ? undefined : DRAFT_FOOTER,
    actionIds: heldActionIds(draft),
  };
}

/** One card per composed draft: who it goes to, what it says, Send, and Open in Gmail. */
export function buildEmailComposeCards(drafts: BotEmailDraft[]): Card[] {
  return drafts.map(buildDraftCard);
}
