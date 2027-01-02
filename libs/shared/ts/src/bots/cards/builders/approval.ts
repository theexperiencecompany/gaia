import {
  approvalAgeSeconds,
  approvalOutcomeLabel,
  formatApprovalAge,
  isSettled,
} from "../../../chat/approvals";
import type { ApprovalRequestData } from "../../../chat/approvals.types";
import { flattenArgsPreview } from "../../../utils/argsPreview";
import { type BotActionable, heldActionIds } from "../invoke";
import type {
  Card,
  CardBlock,
  CardField,
  CardInvokeAction,
  CardReplyAction,
  CardStatusTone,
} from "../types";
import { joinMeta } from "./card-parts";

/** An approval as a bot receives it: with its Approve and Deny action ids. */
type BotApproval = ApprovalRequestData & BotActionable<"approve" | "deny">;

/** A value longer than this, or spanning lines, reads as a quote, not a table cell. */
const FIELD_VALUE_MAX = 80;
const REVISE_LABEL = "Suggest changes";
const FEEDBACK_CITE = "Your note";

/** What a text-only platform's user does instead of tapping; by number when others wait beside it. */
const decisionHint = (number: number | null | undefined): string => {
  const which = number == null ? "" : ` ${number}`;
  return `Reply **yes${which}** to approve, **no${which}** to decline, or tell me what to change.`;
};

const DECISION_BUTTONS = [
  { verb: "approve", label: "Approve", style: "primary" },
  { verb: "deny", label: "Deny", style: "danger" },
] as const;

/** Approve / Deny buttons, each one the API made tappable. */
function decisionActions(data: BotApproval): CardInvokeAction[] {
  return DECISION_BUTTONS.flatMap(({ verb, label, style }) => {
    const actionId = data.bot_actions?.[verb];
    if (!actionId) return [];
    const action: CardInvokeAction = {
      kind: "invoke",
      label,
      actionId,
      objectKey: data.approval_id,
      style,
    };
    return [action];
  });
}

/** "Suggest changes": the answer is a chat reply, which the approval resolver reads as a rejection with that feedback. */
const REVISE_ACTION: CardReplyAction = {
  kind: "reply",
  label: REVISE_LABEL,
  prompt: "revise_approval",
};

/** Rows arrive as "subject"; a label reads "Subject", as on the web card. */
function capitalize(text: string): string {
  return text.charAt(0).toUpperCase() + text.slice(1);
}

/** Text up to this long is shown open: an email is read here before it is approved. */
const OPEN_TEXT_MAX = 1000;

function isLongValue(value: string): boolean {
  return value.length > FIELD_VALUE_MAX || value.includes("\n");
}

/**
 * What the call will do, the way the web card shows it: server-formatted
 * description details when present (falling back to flattened args_preview),
 * with long/expandable values as collapsible quotes named by their field.
 */
function argumentBlocks(data: BotApproval): CardBlock[] {
  const fields: CardField[] = [];
  const quotes: CardBlock[] = [];
  if (data.description.details.length > 0) {
    // A changed fact can fall outside the detail cap; it still shows, once.
    const shown = new Set(data.description.details.map((d) => d.label));
    const changed = (data.description.changes ?? []).filter(
      (change) => !shown.has(change.label),
    );
    for (const detail of [...data.description.details, ...changed]) {
      if (detail.expandable || isLongValue(detail.value)) {
        quotes.push({
          kind: "quote",
          markdown: detail.value,
          collapsible: detail.value.length > OPEN_TEXT_MAX,
          cite: detail.label,
        });
      } else {
        fields.push({ label: detail.label, value: detail.value });
      }
    }
    return [
      ...(fields.length > 0 ? [{ kind: "fields" as const, fields }] : []),
      ...quotes,
    ];
  }

  const { rows, omitted } = flattenArgsPreview(data.args_preview);
  for (const row of rows) {
    const key = capitalize(row.key);
    const label = row.group ? `${row.group} ${key}` : key;
    if (isLongValue(row.value)) {
      quotes.push({
        kind: "quote",
        markdown: row.value,
        collapsible: true,
        cite: label,
      });
    } else {
      fields.push({ label, value: row.value });
    }
  }
  if (omitted > 0) fields.push({ label: "More", value: `${omitted} more` });
  return [
    ...(fields.length > 0 ? [{ kind: "fields" as const, fields }] : []),
    ...quotes,
  ];
}

function pendingFooter(data: BotApproval): string | undefined {
  const ageSeconds = approvalAgeSeconds(data.asked_at, Date.now());
  return joinMeta([
    data.integration_name,
    ageSeconds != null ? formatApprovalAge(ageSeconds) : null,
  ]);
}

function pendingCard(data: BotApproval): Card {
  const decisions = decisionActions(data);
  const hint = decisionHint(data.number);
  const { headline } = data.description;
  const blocks: CardBlock[] = [...argumentBlocks(data)];
  if (decisions.length === 0) {
    blocks.push({ kind: "text", markdown: hint });
  }
  return {
    title: data.number == null ? headline : `#${data.number} ${headline}`,
    accent: "warning",
    status: { label: "Needs approval", tone: "warning" },
    blocks,
    actions: decisions.length > 0 ? [...decisions, REVISE_ACTION] : [],
    ...(decisions.length > 0 ? { textHint: hint } : {}),
    footer: pendingFooter(data),
    actionIds: heldActionIds(data),
  };
}

/** The receipt's badge colour per decided status. */
const SETTLED_TONE: Partial<
  Record<ApprovalRequestData["status"], CardStatusTone>
> = {
  approved: "success",
  approved_with_change: "success",
  denied: "danger",
};

/** The receipt's headline per decided status; the detail is the card body. */
function settledTitle(data: BotApproval): string {
  switch (data.status) {
    case "approved":
      return data.decider === "auto" ? "Approved automatically" : "Approved";
    case "approved_with_change":
      return "Approved with a change";
    case "denied":
      return "Not approved";
    case "expired":
      return "Expired";
    case "cancelled":
      return "Cancelled";
    case "withdrawn":
      return "Withdrawn";
    default:
      return approvalOutcomeLabel(data);
  }
}

/** A decided approval: the receipt the tapped card turns into, the user's note quoted. */
function settledCard(data: BotApproval): Card {
  const blocks: CardBlock[] = [
    { kind: "text", markdown: data.description.headline },
  ];
  if (data.status === "denied" && data.feedback?.trim()) {
    blocks.push({
      kind: "quote",
      markdown: data.feedback.trim(),
      cite: FEEDBACK_CITE,
    });
  } else {
    blocks.push({ kind: "text", markdown: `_${approvalOutcomeLabel(data)}_` });
  }
  const title = settledTitle(data);
  return {
    title,
    accent: "brand",
    status: { label: title, tone: SETTLED_TONE[data.status] ?? "info" },
    blocks,
    actions: [],
    footer: data.integration_name ?? undefined,
    actionIds: heldActionIds(data),
  };
}

/**
 * The HIL approval prompt: what will run and with what, Approve / Deny, and
 * "Suggest changes" for a rejection that tells the agent what to redo. Once
 * decided, the receipt a tapped card is updated to.
 */
export function buildApprovalCards(data: BotApproval): Card[] {
  return [isSettled(data) ? settledCard(data) : pendingCard(data)];
}

/**
 * Only a waiting approval is posted as a new card: settled ones (auto-approved,
 * or a resumed decision) are re-emitted mid-stream and narrated by the agent's
 * own reply, so posting them would fragment it.
 */
export function isApprovalPosted(data: BotApproval): boolean {
  return !isSettled(data);
}
