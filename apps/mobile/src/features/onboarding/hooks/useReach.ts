import { useEffect, useEffectEvent, useState } from "react";
import type { ReachPort } from "../onboarding-ports.types";

const report = (error: unknown) =>
  console.warn("[onboarding] notifications:", error);

/**
 * Asking about notifications. Whatever is answered, whatever goes wrong with it, and when there
 * is nothing left to ask, `onSettled` follows once.
 */
export function useReach(port: ReachPort, onSettled: () => void) {
  /** Null while the phone is still finding out, and when it need not ask. */
  const [canAsk, setCanAsk] = useState<true | null>(null);
  /** They are looking at the system's prompt. */
  const [isAsking, setIsAsking] = useState(false);
  const look = useEffectEvent(() =>
    port.canAsk().catch((error: unknown) => {
      report(error);
      return false;
    }),
  );
  const settled = useEffectEvent(onSettled);
  useEffect(() => {
    let isGone = false;
    void look().then((answer) => {
      if (isGone) return;
      if (answer) setCanAsk(true);
      else settled();
    });
    return () => {
      isGone = true;
    };
  }, []);

  const settle = (answer: () => Promise<void>) => {
    if (isAsking) return;
    setIsAsking(true);
    void answer().catch(report).then(onSettled);
  };
  return {
    canAsk,
    isAsking,
    accept: () => settle(port.accept),
    decline: () => settle(port.decline),
  };
}
