import { type Opening, openingFor } from "@shared/mascot/moments";
import { useSettling } from "@shared/mascot/useSettling";
import { useWriting } from "@shared/mascot/useWriting";
import { getCompleteTimeBasedGreeting } from "@shared/utils";
import { firstNameOf } from "@shared/utils/firstName";
import { useQuery } from "@tanstack/react-query";
import {
  type RefObject,
  useDeferredValue,
  useEffect,
  useMemo,
  useState,
  useSyncExternalStore,
} from "react";
import { useCurrentUser } from "@/features/auth/hooks/useCurrentUser";
import { api } from "@/lib/api/typed";
import { useInputText } from "@/stores/composerStore";
import { caretBeside } from "./caret";
import type { SlotAct } from "./slots.types";

const A_MINUTE_MS = 60_000;

// Shared minute clock store so mounting useNow() never triggers a synchronous
// setState-in-effect extra render on /c and all listeners share one interval.
let currentMinute = new Date();
const minuteListeners = new Set<() => void>();
let minuteTimer: ReturnType<typeof setInterval> | null = null;

function subscribeMinute(listener: () => void): () => void {
  if (minuteListeners.size === 0) {
    currentMinute = new Date();
    minuteTimer = setInterval(() => {
      currentMinute = new Date();
      for (const fn of minuteListeners) fn();
    }, A_MINUTE_MS);
  }
  minuteListeners.add(listener);
  return () => {
    minuteListeners.delete(listener);
    if (minuteListeners.size === 0 && minuteTimer !== null) {
      clearInterval(minuteTimer);
      minuteTimer = null;
    }
  };
}

const getMinuteSnapshot = () => currentMinute;
const getServerMinuteSnapshot = () => null;

/** The time, told again every minute; null until the page is the reader's own, whose clock the server does not know. */
function useNow(): Date | null {
  return useSyncExternalStore(
    subscribeMinute,
    getMinuteSnapshot,
    getServerMinuteSnapshot,
  );
}

/** How the user's new chat opens: by what is going on for them, or by the clock alone. Only a new chat asks the server. */
export function useNewChatOpening(isNewChat: boolean): Opening | null {
  const user = useCurrentUser();
  const now = useNow();
  const { data } = useQuery({
    queryKey: ["user", "moment"],
    queryFn: () => api.get("/api/v1/user/moment", { silent: true }),
    staleTime: A_MINUTE_MS,
    refetchInterval: A_MINUTE_MS,
    enabled: isNewChat,
  });
  const name = user && firstNameOf(user);
  // Picked once for a visit: the next minute is no reason for other words.
  const greeting = useMemo(() => getCompleteTimeBasedGreeting(name), [name]);
  return useMemo(() => {
    if (!now) return null;
    const opening = openingFor(data?.moment, now, name);
    return opening.isByClock ? { ...opening, greeting, line: null } : opening;
  }, [now, data?.moment, name, greeting]);
}

/** What GAIA does on a new chat: what the moment has it do, until someone writes to it. */
export function useNewChatGaia(
  { activity }: Opening,
  inputRef: RefObject<HTMLTextAreaElement | null>,
): { act: SlotAct; isWriting: boolean } {
  // GAIA may lag behind the letters; they never wait for it.
  const draft = useDeferredValue(useInputText());
  const [caret, setCaret] = useState(0);
  useEffect(() => {
    // Read again with every letter.
    if (draft && inputRef.current) setCaret(caretBeside(inputRef.current));
  }, [draft, inputRef]);
  const rests = useSettling(activity);
  const writing = useWriting(draft, caret, activity);
  const targetActivity = writing ? writing.activity : rests;
  const activityState = targetActivity.state;
  const activityMood =
    "mood" in targetActivity ? targetActivity.mood : undefined;
  const gazeX = writing?.gaze?.x;
  const gazeY = writing?.gaze?.y;
  const act = useMemo<SlotAct>(() => {
    const resolvedActivity =
      activityMood !== undefined
        ? { state: activityState, mood: activityMood }
        : { state: activityState };
    return gazeX !== undefined && gazeY !== undefined
      ? {
          activity: resolvedActivity as SlotAct["activity"],
          gaze: { x: gazeX, y: gazeY },
        }
      : { activity: resolvedActivity as SlotAct["activity"] };
  }, [activityState, activityMood, gazeX, gazeY]);
  return { act, isWriting: draft.length > 0 };
}
