import type { ReactNode } from "react";
import { useState } from "react";
import { RaisedButton } from "@/components/card-kit/raised-button";
import { usePaceDone } from "../hooks/usePaceDone";
import { ConversationFooter } from "./ConversationFooter";
import { ThreadRow } from "./ThreadRow";
import { Turn } from "./Turn";

export interface Asking {
  isWaiting: boolean;
  /** Counts the tries, so each has its own dots and its own answer. */
  attempt: number;
  ask: () => void;
}

/** Ask for something the person is waiting on, and know that they are. */
export function useAsking(request: () => Promise<unknown>): Asking {
  const [isWaiting, setIsWaiting] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const ask = () => {
    setAttempt((tries) => tries + 1);
    setIsWaiting(true);
    void request().finally(() => setIsWaiting(false));
  };
  return { isWaiting, attempt, ask };
}

interface ClosingTurnProps {
  /** Null while GAIA is still finding out. */
  lines: readonly string[] | null;
  revealKey: string;
  waitingLine?: string;
  isStillWorking?: boolean;
  action?: { label: string; onPress: () => void; testID: string };
  /** Under GAIA's words, once they are said. */
  children?: ReactNode;
}

/** A turn after the questions: what GAIA says, and the one thing to do about it. */
export function ClosingTurn({ action, children, ...turn }: ClosingTurnProps) {
  const isSaid = usePaceDone(turn.revealKey) && turn.lines !== null;
  return (
    <>
      <Turn key={turn.revealKey} {...turn} />
      {isSaid && children ? (
        <ThreadRow canStart={false}>{children}</ThreadRow>
      ) : null}
      {isSaid && action ? (
        <ConversationFooter id={action.testID}>
          <RaisedButton
            isWide
            testID={action.testID}
            label={action.label}
            onPress={action.onPress}
          />
        </ConversationFooter>
      ) : null}
    </>
  );
}
