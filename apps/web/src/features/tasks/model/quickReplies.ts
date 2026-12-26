import type { QuickAnswer } from "@/features/tasks/hooks/useQuickAnswer";

/** The ways to answer the short replies still ticked, all at once, as one ask is answered. */
export function asOneAsk(
  { ticks: { ticked }, isChanging, isBusy, send, tomorrow }: QuickAnswer,
  all: number,
) {
  const count = ticked.length;
  const label = count === all ? `Send all ${all}` : `Send ${count}`;
  return {
    isBusy,
    main: {
      label: count === 0 ? "Tick what to send" : label,
      onPress: () => void send(),
      isDisabled: isChanging || count === 0,
    },
    onLater: count > 0 ? () => void tomorrow() : undefined,
  };
}
