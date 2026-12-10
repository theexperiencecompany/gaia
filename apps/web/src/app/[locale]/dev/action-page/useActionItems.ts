import { useCallback, useState } from "react";
import type { ActionItem } from "./fixtures";

/** Open items of a message page; dismissing one removes it. */
export function useActionItems(initial: readonly ActionItem[]) {
  const [dismissedIds, setDismissedIds] = useState<ReadonlySet<string>>(
    () => new Set(),
  );
  const items = initial.filter((item) => !dismissedIds.has(item.id));
  const dismiss = useCallback((id: string) => {
    setDismissedIds((prev) => new Set(prev).add(id));
  }, []);
  return { items, dismiss };
}
