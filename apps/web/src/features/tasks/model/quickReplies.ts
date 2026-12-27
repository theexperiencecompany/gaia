import type { QuickAnswer } from "@/features/tasks/hooks/useQuickAnswer";
import type { AskingTask } from "@/features/tasks/model/askModel.types";

/** The ways to answer the short replies still ticked, all at once, as one ask is answered. */
export function asOneAsk(
  { ticks: { ticked }, isChanging, isBusy, send, later }: QuickAnswer,
  replies: AskingTask[],
) {
  const count = ticked.length;
  const label = `Send ${count === replies.length ? "all " : ""}${count}`;
  return {
    isBusy,
    main: {
      label: count === 0 ? "Tick what to send" : label,
      onPress: () => void send(),
      isDisabled: isChanging || count === 0,
    },
    later:
      count > 0
        ? {
            times: replies[0].ask.ways.later,
            onPick: (time: Parameters<typeof later>[0]) => void later(time),
          }
        : undefined,
  };
}
