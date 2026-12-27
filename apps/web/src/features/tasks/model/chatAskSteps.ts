import type { AskStep, LinkAnswerRequest } from "@shared/api/generated";
import type { ApprovalRequestData } from "@shared/chat";

import type { AskingTask } from "@/features/tasks/model/askModel.types";
import { plainText } from "@/features/tasks/model/plainText";

/** Longer than this, an answer is behind its line instead of in it. */
const ANSWER_LINE_MAX_CHARS = 120;

const stepBy = (
  by: AskStep["by"],
  did: string,
  more: Partial<AskStep> = {},
): AskStep => ({
  by,
  name: null,
  address: null,
  app: null,
  did,
  said: null,
  text: null,
  at: null,
  is_talk: false,
  ...more,
});

/** "GAIA asked “Which flowers?”", with its mark; it opens to what GAIA had by then. */
export const askedStep = (
  question: string,
  more: Pick<Partial<AskStep>, "text" | "at"> = {},
) => stepBy("gaia", `asked “${plainText(question)}”`, { app: "gaia", ...more });

/** "You answered “Tulips”"; a long answer opens, and one with no words here only says you did. */
export function answeredStep(
  words: string | null,
  at: string | null = null,
  did: "answered" | "asked" = "answered",
): AskStep {
  const isShort =
    words !== null &&
    words.length <= ANSWER_LINE_MAX_CHARS &&
    !words.includes("\n");
  return isShort
    ? stepBy("you", `${did} “${words}”`, { at })
    : stepBy("you", did, { text: words, at });
}

/** "You said yes", or "You said yes to 2" when it was not to all of them. */
const saidStep = (
  word: "yes" | "no",
  count: number,
  of: number,
  more: Pick<Partial<AskStep>, "text" | "at"> = {},
) =>
  stepBy(
    "you",
    count === of ? `said ${word}` : `said ${word} to ${count}`,
    more,
  );

const putOffStep = () => stepBy("you", "left this for later");

/** What you answered, as its chat tells it; unset for what is no answer to a question or a yes to anything. */
export function stepOf(
  { ask: { kind, actions } }: AskingTask,
  { answer, words, approval_ids = [] }: LinkAnswerRequest,
): AskStep | undefined {
  if (answer === "later") return putOffStep();
  if (answer === "say")
    return kind === "blind"
      ? undefined
      : answeredStep(
          words ?? null,
          null,
          kind === "read" ? "asked" : "answered",
        );
  const isDecision = kind === "draft" || kind === "approval";
  if (!isDecision || (answer !== "yes" && answer !== "no")) return undefined;
  return saidStep(answer, approval_ids.length, actions.length);
}

export const droppedStep = (at: string | null = null) =>
  stepBy("gaia", "no longer needs this", { at });

const ANSWERS: Partial<Record<ApprovalRequestData["status"], "yes" | "no">> = {
  approved: "yes",
  approved_with_change: "yes",
  denied: "no",
};

const headlinesOf = (approvals: ApprovalRequestData[]) =>
  approvals.map(({ description }) => description.headline);

/** What you decided of what GAIA stopped at, the yeses first; it opens to which ones when it was not all. */
export function decisionSteps(
  approvals: ApprovalRequestData[],
  at?: string,
): AskStep[] {
  return (["yes", "no"] as const).flatMap((word) => {
    const same = approvals.filter(({ status }) => ANSWERS[status] === word);
    if (same.length === 0) return [];
    const isAll = same.length === approvals.length;
    const change = same.length === 1 ? same[0].feedback : null;
    const text = isAll ? change : headlinesOf(same).join("\n");
    return [saidStep(word, same.length, approvals.length, { text, at })];
  });
}

const isMail = ({ integration_name, description }: ApprovalRequestData) =>
  integration_name?.toLowerCase() === "gmail" && Boolean(description.to);

const asPartOfASentence = (headline: string) =>
  headline.replace(/^./u, (first) => first.toLowerCase());

/** "GAIA asked to send 3 emails"; it opens to which ones, and what GAIA said of them. */
export function askedToDoStep(
  approvals: ApprovalRequestData[],
  told?: string,
): AskStep {
  const [{ description, asked_at }] = approvals;
  const count = approvals.length;
  const several = approvals.every(isMail)
    ? `send ${count} emails`
    : `do ${count} things`;
  const written = description.details.find((detail) => detail.written)?.written;
  const asList = headlinesOf(approvals)
    .map((headline) => `- ${headline}`)
    .join("\n");
  const more = count > 1 ? [asList, told] : [told ?? written];
  return stepBy(
    "gaia",
    `asked to ${count > 1 ? several : asPartOfASentence(description.headline)}`,
    {
      app: "gaia",
      text: more.filter(Boolean).join("\n\n") || null,
      at: asked_at,
    },
  );
}
