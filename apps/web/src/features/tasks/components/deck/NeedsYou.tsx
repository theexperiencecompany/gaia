"use client";

import { DeckMessage } from "@/features/tasks/components/deck/DeckMessage";
import { DeckScreen } from "@/features/tasks/components/deck/DeckScreen";
import { useAskToken } from "@/features/tasks/hooks/useAskToken";

/** What a message from GAIA opens: everything that waits for you, one card at a time, with no sign-in. */
export function NeedsYou() {
  const token = useAskToken();
  if (token === undefined) return null;
  if (token === null)
    return (
      <DeckMessage
        title="This link is missing its end"
        line="Open it again from GAIA's message."
      />
    );
  return <DeckScreen token={token} />;
}
