import { ApiError } from "../api/apiError";
import type {
  ApprovalDecisionResponse,
  PushData,
  ReminderResponse,
} from "../api/generated";
import { APPROVAL_COPY } from "../chat/approvalCopy";
import {
  type ApprovalDecision,
  type ApprovalDecisionPayload,
  type ApprovalRequestData,
  approvalAgeSeconds,
  approvalOutcomeLabel,
  isSettled,
  needsReconfirm,
} from "../chat/approvals";
import { endAfterDecision } from "../utils/approvalSettle";

/** The buttons a notification carries; the app names them to the system by these ids. */
export const PUSH_ACTION = {
  APPROVE: "approve",
  DENY: "deny",
  REPLY: "reply",
  SNOOZE: "snooze",
} as const;

export const PUSH_COPY = {
  otherAccount: "That was for another account.",
  askedLongAgo: "GAIA asked this a while ago. Check it, then approve it here.",
  approvalGone: "That approval is no longer here.",
  snoozedUntil: (time: string) => `I'll remind you again at ${time}.`,
  snoozed: "I'll remind you again later.",
  notSnoozable: "That reminder can't be snoozed any more.",
  snoozeFailed: "Couldn't snooze that. Check your connection and try again.",
} as const;

const DECISIONS: Partial<Record<string, ApprovalDecision>> = {
  [PUSH_ACTION.APPROVE]: "approve",
  [PUSH_ACTION.DENY]: "deny",
};
const HTTP_NOT_FOUND = 404;

const clock = (at: string): string =>
  new Date(at).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });

/** What the user did with a notification: a button's id and what they typed, or neither for a plain tap. */
export interface PushPress {
  action: string;
  text?: string;
}

/** What the app gives the handler: its screens, its requests and its toasts. */
export interface PushActionPorts {
  /** Go where the push points; false when its chat cannot be shown, which it has told the user. */
  open: (push: PushData) => Promise<boolean>;
  /** The approval's card as the server has it now; null when the chat holds none. */
  readApproval: (
    conversationId: string,
    approvalId: string,
  ) => Promise<ApprovalRequestData | null>;
  decide: (
    approvalId: string,
    decision: ApprovalDecisionPayload,
  ) => Promise<ApprovalDecisionResponse>;
  send: (conversationId: string, text: string) => Promise<void>;
  /** Keep words that could not be sent where the user can still send them. */
  keepDraft: (text: string) => void;
  snooze: (
    reminderId: string,
    notificationId: string,
  ) => Promise<Pick<ReminderResponse, "scheduled_at">>;
  say: (message: string) => void;
  sayFailed: (message: string) => void;
  /** Log what went wrong; the user is told by sayFailed, or keeps their words. */
  onError: (what: string, error: unknown) => void;
}

/** Finish in the open app what the user pressed on a notification, and show how it went. */
export function createPushActions(ports: PushActionPorts) {
  /** Approvals being decided: a second press meanwhile is the same press. */
  const deciding = new Set<string>();

  async function decideFresh(
    conversationId: string,
    approvalId: string,
    decision: ApprovalDecision,
  ): Promise<void> {
    // Read again first, so the button decides only what its card in the chat still would.
    const card = await ports.readApproval(conversationId, approvalId);
    if (!card) return ports.say(PUSH_COPY.approvalGone);
    if (isSettled(card)) return ports.say(approvalOutcomeLabel(card));
    const age = approvalAgeSeconds(card.asked_at, Date.now());
    if (decision === "approve" && needsReconfirm(age))
      return ports.say(PUSH_COPY.askedLongAgo);
    const answer = await ports.decide(approvalId, { decision, scope: "once" });
    const end = endAfterDecision(decision, answer);
    ports.say(
      end
        ? approvalOutcomeLabel({ ...card, ...end })
        : APPROVAL_COPY.alreadyDecided,
    );
  }

  async function decide(
    push: PushData,
    decision: ApprovalDecision,
  ): Promise<void> {
    const { approval_id: approvalId, conversation_id: conversationId } = push;
    if (approvalId && deciding.has(approvalId)) return;
    if (approvalId) deciding.add(approvalId);
    try {
      const isOpen = await ports.open(push);
      if (!isOpen || !approvalId || !conversationId) return;
      await decideFresh(conversationId, approvalId, decision);
    } catch (error) {
      ports.onError("an approval was not decided", error);
      // The card is on screen, still waiting: it is where to try again.
      ports.sayFailed(APPROVAL_COPY.submitFailed);
    } finally {
      if (approvalId) deciding.delete(approvalId);
    }
  }

  async function reply(push: PushData, text: string): Promise<void> {
    try {
      const isOpen = await ports.open(push);
      if (isOpen && text && push.conversation_id)
        return await ports.send(push.conversation_id, text);
    } catch (error) {
      ports.onError("a reply was not sent", error);
    }
    if (text) ports.keepDraft(text);
  }

  async function snooze(push: PushData): Promise<void> {
    if (!push.reminder_id) return;
    try {
      const { scheduled_at: at } = await ports.snooze(
        push.reminder_id,
        push.notification_id,
      );
      ports.say(at ? PUSH_COPY.snoozedUntil(clock(at)) : PUSH_COPY.snoozed);
    } catch (error) {
      ports.onError("a reminder was not snoozed", error);
      const isGone =
        error instanceof ApiError && error.status === HTTP_NOT_FOUND;
      ports.sayFailed(isGone ? PUSH_COPY.notSnoozable : PUSH_COPY.snoozeFailed);
    }
  }

  /** Do what was pressed, for the person the push was sent to and no one else. */
  return async (
    push: PushData,
    { action, text = "" }: PushPress,
    userId: string,
  ): Promise<void> => {
    if (push.user_id !== userId) return ports.say(PUSH_COPY.otherAccount);
    const decision = DECISIONS[action];
    if (decision) return decide(push, decision);
    if (action === PUSH_ACTION.REPLY) return reply(push, text.trim());
    if (action === PUSH_ACTION.SNOOZE) return snooze(push);
    await ports.open(push);
  };
}
