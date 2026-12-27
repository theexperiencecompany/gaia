import type { AskPlace } from "@/features/tasks/components/asks/AskFrame";

interface Listed {
  id: string;
}

const wayTo = (item: Listed | undefined, open: (item: Listed) => void) =>
  item && (() => open(item));

/** Where the open one stands among those listed with it, and the way to its neighbours. */
export function placeAmong(
  items: Listed[],
  id: string | null | undefined,
  open: (item: Listed) => void,
): AskPlace {
  const at = items.findIndex((item) => item.id === id);
  return {
    at: at + 1,
    of: at < 0 ? 0 : items.length,
    onBack: wayTo(items[at - 1], open),
    onNext: at < 0 ? undefined : wayTo(items[at + 1], open),
  };
}

/** The way on from one that is not listed any more: what its task asks now, or the one that stands in its place. */
export const placeLeft = (
  items: Listed[],
  at: number,
  open: (item: Listed) => void,
  toNew?: () => void,
): AskPlace => ({
  at: 0,
  of: 0,
  onBack: wayTo(items[at - 1], open),
  onNext: toNew ?? wayTo(items[at], open),
});
