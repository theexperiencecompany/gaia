import { useEffect, useState } from "react";
import type { Decide } from "../gaia/asks";
import {
  afterAsking,
  asking,
  CHAT_STATES,
  type ChatMoment,
  type ChatStateName,
  turnFor,
} from "./chat-states";

const ANSWER_MS = 500;

/** A chat with no server behind it: it plays one state, and answers whatever is sent or decided. */
export function useMadeUpChat(state: ChatStateName) {
  const [play, setPlay] = useState<{ moments: ChatMoment[]; nth: number }>(
    () => ({ moments: CHAT_STATES[state](), nth: 0 }),
  );
  const [sent, setSent] = useState(0);
  const moment = play.moments[play.nth];
  useEffect(() => {
    if (!moment?.ms) return;
    const timer = setTimeout(
      () =>
        setPlay(({ moments, nth }) => ({
          moments,
          nth: Math.min(nth + 1, moments.length - 1),
        })),
      moment.ms,
    );
    return () => clearTimeout(timer);
  }, [moment]);

  if (!moment) throw new Error(`Nothing is written for ${state}`);
  const start = (moments: ChatMoment[]) => setPlay({ moments, nth: 0 });
  const decide: Decide = async (approvalId, decision) => {
    await new Promise((resolve) => setTimeout(resolve, ANSWER_MS));
    const left = (moment.asks ?? []).filter(
      ({ approval_id }) => approval_id !== approvalId,
    );
    if (left.length > 0) start([asking(left)]);
    else if (decision === "deny") start(afterAsking(false));
    else start([asking([]), ...afterAsking(true)]);
    return true;
  };
  return {
    moment,
    isBusy: moment.working !== undefined || moment.activity.state === "writing",
    send: (text: string) => {
      setSent(sent + 1);
      start(turnFor(text, moment.rows, `sent-${sent}`));
    },
    stop: () => start([{ rows: moment.rows, activity: { state: "idle" } }]),
    decide,
  };
}
