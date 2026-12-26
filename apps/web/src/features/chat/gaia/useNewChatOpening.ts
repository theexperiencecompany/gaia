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
} from "react";
import { useCurrentUser } from "@/features/auth/hooks/useCurrentUser";
import { api } from "@/lib/api/typed";
import { useInputText } from "@/stores/composerStore";
import { caretBeside } from "./caret";
import type { SlotAct } from "./slots.types";

const A_MINUTE_MS = 60_000;

/** The time, told again every minute; null until the page is the reader's own, whose clock the server does not know. */
function useNow(): Date | null {
  const [now, setNow] = useState<Date | null>(null);
  useEffect(() => {
    setNow(new Date());
    const timer = setInterval(() => setNow(new Date()), A_MINUTE_MS);
    return () => clearInterval(timer);
  }, []);
  return now;
}

/** How the user's new chat opens: by what is going on for them, or by the clock alone. */
export function useNewChatOpening(): Opening | null {
  const user = useCurrentUser();
  const now = useNow();
  const { data } = useQuery({
    queryKey: ["user", "moment"],
    queryFn: () => api.get("/api/v1/user/moment", { silent: true }),
    refetchInterval: A_MINUTE_MS,
    refetchOnMount: "always",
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
  // Compared as text: both are made anew on every render.
  const does = JSON.stringify(writing ?? { activity: rests });
  const act = useMemo(() => JSON.parse(does) as SlotAct, [does]);
  return { act, isWriting: draft.length > 0 };
}
