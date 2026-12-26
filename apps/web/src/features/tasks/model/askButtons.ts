import type { AskElsewhere } from "@shared/api/generated";
import { ASK_AGAIN, DROP_IT, STOP_WATCHING } from "@/features/tasks/constants";
import type { AskAnswer } from "@/features/tasks/hooks/useAskAnswer";
import type { QuickAnswer } from "@/features/tasks/hooks/useQuickAnswer";
import { areMessages, mailsBy } from "@/features/tasks/model/actionModel";
import { isYesNo, optionsOf } from "@/features/tasks/model/askModel";
import type { AskingTask } from "@/features/tasks/model/askModel.types";
import { isRepeating } from "@/features/tasks/model/taskModel";

/** What you did to an ask on its page before you say yes. */
export interface AskEdits {
  words?: string;
  own?: Readonly<Record<string, string>>;
  picked?: string;
  /** GAIA is changing a text of it, so what would go out is not what you asked for yet. */
  isChanging?: boolean;
}

export interface AskButton {
  label: string;
  onPress: () => void;
  /** It needs something of you first, which its label says. */
  isDisabled?: boolean;
}

/** What starts it is the trouble: a task that is gone. */
export const isAboutStart = ({ ask: { kind } }: AskingTask) =>
  kind === "broken_link";

/** A watch that can't see its page, and no sign-in would help: you say where to look, or take what GAIA found. */
export const isLost = ({ ask: { kind, connects } }: AskingTask) =>
  kind === "blind" && !connects;

/** Nothing on its card can put it right, only its settings can. */
export const isFixedInSettings = (task: AskingTask) =>
  isAboutStart(task) ||
  ((task.ask.kind === "connect" || task.ask.kind === "reconnect") &&
    !task.ask.connects);

/** What opens the settings that put it right. */
function fixLabel({ ask: { kind } }: AskingTask) {
  return kind === "broken_link" ? "Choose when it starts" : "Fix it";
}

/** "Send it", "Send all 10", "Yes to 3": a yes or no to what is still ticked, by what it does. */
export function decideLabel(
  word: "yes" | "no",
  { ask: { actions } }: AskingTask,
  ticked: number,
): string {
  const areSent = areMessages(actions);
  if (ticked === 0) return areSent ? "Tick what to send" : "Tick what to do";
  const isAll = ticked === actions.length;
  if (areSent && word === "no")
    return isAll ? "Don't send" : `Don't send ${ticked}`;
  const isOne = actions.length === 1;
  const count = isAll ? `all ${ticked}` : `${ticked}`;
  if (areSent) return isOne ? "Send it" : `Send ${count}`;
  const said = word === "yes" ? "Yes" : "No";
  return isOne ? said : `${said} to ${count}`;
}

/** "Watch LinkedIn". */
export const watchLabel = ({ site }: AskElsewhere) => `Watch ${site}`;

/** "Leave Jonas out": the no to sending mails that reached nobody somewhere else. */
export function leaveOutLabel({ ask: { mails } }: AskingTask): string {
  const [first, ...others] = mailsBy(mails).lost;
  if (others.length > 0) return "Leave them out";
  return first?.name ? `Leave ${first.name} out` : "Leave it out";
}

/** It sends mails again that reached nobody, once you say yes to where. */
export const isSecondTry = ({ ask }: AskingTask) =>
  ask.kind === "approval" && ask.mails.length > 0;

/** The one thing an ask wants from you; unset when it is answered in words. */
export function mainButton(
  task: AskingTask,
  answer: AskAnswer,
  { words, own, picked, isChanging }: AskEdits,
  /** Opens the task's settings, where some things are put right. */
  onFix: () => void,
): AskButton | undefined {
  const { ask } = task;
  if (ask.asked_back) return undefined;
  if (isFixedInSettings(task)) return { label: fixLabel(task), onPress: onFix };
  if (isLost(task)) {
    if (!ask.elsewhere) return undefined;
    return {
      label: watchLabel(ask.elsewhere),
      onPress: () => void answer.watchElsewhere(),
    };
  }
  switch (ask.kind) {
    case "draft":
      return {
        label: `Send to ${ask.draft?.call_name ?? "them"}`,
        onPress: () => void answer.send(words),
        isDisabled: isChanging,
      };
    case "approval": {
      const ticked = answer.ticks.ticked.length;
      const [{ to }] = ask.actions;
      return {
        label:
          isSecondTry(task) && ask.actions.length === 1 && to
            ? `Send to ${to}`
            : decideLabel("yes", task, ticked),
        onPress: () => void answer.decide("approve", own),
        isDisabled: isChanging || ticked === 0,
      };
    }
    case "question":
      if (isYesNo(task))
        return { label: "Yes", onPress: () => void answer.reply("Yes") };
      if (ask.is_missed && !picked)
        return { label: ASK_AGAIN, onPress: () => void answer.askAgain() };
      if (optionsOf(task).length === 0) return undefined;
      return {
        label: picked ? `Answer: ${picked}` : "Choose one",
        onPress: () => picked && void answer.reply(picked),
        isDisabled: !picked,
      };
    case "undelivered": {
      const [again] = ask.choices;
      return again === undefined
        ? undefined
        : { label: again, onPress: () => void answer.resend(again) };
    }
    case "read":
      return { label: "Mark as read", onPress: () => void answer.markRead() };
    case "connect":
    case "reconnect":
    case "blind":
      return {
        label: ask.kind === "connect" ? "Connect" : "Sign in",
        onPress: answer.signIn,
      };
    default:
      return undefined;
  }
}

/** The no beside that yes; unset when there is nothing to refuse. */
export function denyButton(
  task: AskingTask,
  answer: AskAnswer,
): AskButton | undefined {
  if (task.ask.asked_back) return undefined;
  if (task.ask.is_missed && !isRepeating(task.when))
    return { label: DROP_IT, onPress: () => void answer.stop() };
  if (task.ask.kind === "question" && isYesNo(task))
    return { label: "No", onPress: () => void answer.reply("No") };
  if (task.ask.kind === "blind")
    return { label: STOP_WATCHING, onPress: () => void answer.stop() };
  if (task.ask.kind === "undelivered")
    return {
      label: leaveOutLabel(task),
      onPress: () => void answer.leaveOut(),
    };
  const ticked = answer.ticks.ticked.length;
  if (task.ask.kind !== "approval" || ticked === 0) return undefined;
  return {
    label: isSecondTry(task)
      ? leaveOutLabel(task)
      : decideLabel("no", task, ticked),
    onPress: () => void answer.decide("deny"),
  };
}

/** Whether an ask can wait for tomorrow: a yes or no to a call GAIA is stopped at cannot, nor what waited too long. */
export const canWait = ({ ask }: AskingTask) =>
  ask.kind === "draft" ||
  (ask.kind === "question" &&
    ask.happened !== null &&
    !ask.is_missed &&
    !ask.asked_back);

/** The one press that sends the short replies still ticked. */
export function quickButton(
  { ticks: { ticked }, isChanging, send }: QuickAnswer,
  all: number,
): AskButton {
  const count = ticked.length;
  const label = count === all ? `Send all ${all}` : `Send ${count}`;
  return {
    label: count === 0 ? "Tick what to send" : label,
    onPress: () => void send(),
    isDisabled: isChanging || count === 0,
  };
}
