import { useState } from "react";

export interface Asking {
  isWaiting: boolean;
  /** How many times they asked. */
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
