import type { ConversationView, LoadingRow } from "@gaia/shared/conversation";
import { createActivityHold } from "@gaia/shared/mascot/activityHold";
import {
  activityOf,
  endingOf,
  type MascotActivity,
} from "@gaia/shared/mascot/state";
import { useEffect, useEffectEvent, useRef, useState } from "react";

const RESTING: MascotActivity = { state: "idle" };

/** What GAIA acts out for one chat: each step for a moment at least, then how it ended, then rest. */
export function useChatActivity(
  conversationId: string | null,
  view: ConversationView,
  loading: LoadingRow,
): MascotActivity {
  const [activity, setActivity] = useState(RESTING);
  const [hold] = useState(() => createActivityHold(setActivity));
  useEffect(() => hold.stop, [hold]);

  /** The chat it last worked in: an end belongs only to the one it was seen working in. */
  const workedIn = useRef<string | null>(null);
  // Compared as text: the same act arrives again with every word that streams.
  const act = JSON.stringify(activityOf(view, loading));
  const play = useEffectEvent((shownIn: string | null, shown: string) => {
    if (loading.visible) {
      workedIn.current = shownIn;
      hold.set(JSON.parse(shown) as MascotActivity);
      return;
    }
    const sawItWork = workedIn.current !== null && workedIn.current === shownIn;
    workedIn.current = null;
    hold.set(sawItWork ? { state: endingOf(view) } : RESTING);
  });
  useEffect(() => play(conversationId, act), [conversationId, act]);
  return activity;
}
