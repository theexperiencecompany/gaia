import { CREATE_DRAFTED_WORKFLOW_TOOL } from "@gaia/shared/cards/workflow-draft";
import {
  APPROVAL_REQUEST_TOOL_NAME,
  type ApprovalDecision,
  type ApprovalRequestData,
  approvalAgeSeconds,
  formatApprovalAge,
  needsReconfirm,
} from "@gaia/shared/chat/approvals";
import { type ConversationView, cardData } from "@gaia/shared/conversation";
import { useState } from "react";

/** The approvals this chat waits on, oldest first. A drafted workflow is approved on its own card, where it can be edited. */
export function waitingAsks(view: ConversationView): ApprovalRequestData[] {
  const timelines = [
    ...view.items.flatMap((item) => ("timeline" in item ? item.timeline : [])),
    ...view.drafts.map(({ content }) => content.timeline),
  ];
  const asked = timelines.flatMap(
    (timeline) =>
      cardData(timeline, APPROVAL_REQUEST_TOOL_NAME) as ApprovalRequestData[],
  );
  // While a reply streams, its card is in the draft and in the item; the draft is the newer.
  const byId = new Map(asked.map((ask) => [ask.approval_id, ask]));
  return [...byId.values()].filter(
    ({ status, gated_tool_name }) =>
      status === "waiting" && gated_tool_name !== CREATE_DRAFTED_WORKFLOW_TOOL,
  );
}

export interface AskWords {
  question: string;
  detail: string | null;
  yes: string;
}

/** An approval as a question: what it does, where, and the verb that says yes to it. */
export function wordsOf(
  { description, integration_name }: ApprovalRequestData,
  oldAge: string | null,
): AskWords {
  const yes = description.action.split(" ")[0];
  if (oldAge)
    return {
      question: "Still want this?",
      detail: `${description.headline}, ${oldAge}`,
      yes,
    };
  return {
    question: `${description.headline}?`,
    detail: integration_name ? `In ${integration_name}` : null,
    yes,
  };
}

/** Sends a decision; whether it settled. */
export type Decide = (
  approvalId: string,
  decision: ApprovalDecision,
  feedback?: string,
) => Promise<boolean>;

interface Answer {
  id: string | undefined;
  /** What they wrote they want changed. */
  change: string;
  isSending: boolean;
  /** They said yes to one asked long ago, and are asked once more. */
  isReconfirming: boolean;
}

/** The person's answer to the approval in front of them; each one starts afresh. */
export function useAnswer(
  ask: ApprovalRequestData | undefined,
  decide: Decide,
) {
  const id = ask?.approval_id;
  const [kept, setKept] = useState<Answer | null>(null);
  const [openedAt] = useState(Date.now);
  const answer: Answer =
    kept?.id === id && kept
      ? kept
      : { id, change: "", isSending: false, isReconfirming: false };
  const age = approvalAgeSeconds(ask?.asked_at, openedAt);

  const send = async (decision: ApprovalDecision, feedback?: string) => {
    if (!id || answer.isSending) return;
    setKept({ ...answer, isSending: true });
    if (await decide(id, decision, feedback)) return;
    setKept((now) => (now?.id === id ? { ...now, isSending: false } : now));
  };
  return {
    change: answer.change,
    isSending: answer.isSending,
    words:
      ask &&
      wordsOf(ask, answer.isReconfirming ? formatApprovalAge(age) : null),
    write: (change: string) => setKept({ ...answer, change }),
    sayYes: () => {
      if (needsReconfirm(age) && !answer.isReconfirming)
        setKept({ ...answer, isReconfirming: true });
      else void send("approve");
    },
    sayNo: () => void send("deny"),
    /** An approval with a change asks again, changed. */
    sendChange: () => void send("approve", answer.change.trim()),
  };
}
