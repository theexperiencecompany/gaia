import { useEffect, useEffectEvent, useState } from "react";
import type { ReachPort } from "../onboarding-ports";

const report = (error: unknown) =>
  console.warn("[onboarding] notifications:", error);

/** The last question. Whatever is answered, and whatever goes wrong with it, `onSettled` follows. */
export function useReach(
  isDue: boolean,
  port: ReachPort,
  onSettled: () => void,
) {
  /** Null while the phone is still finding out. */
  const [canAsk, setCanAsk] = useState<boolean | null>(null);
  /** They are looking at the system's prompt. */
  const [isAsking, setIsAsking] = useState(false);
  const look = useEffectEvent(() =>
    port.canAsk().catch((error: unknown) => {
      report(error);
      return false;
    }),
  );
  useEffect(() => {
    if (!isDue) return;
    let isGone = false;
    void look().then((answer) => {
      if (!isGone) setCanAsk(answer);
    });
    return () => {
      isGone = true;
    };
  }, [isDue]);

  const settle = (answer: () => Promise<void>) => {
    if (isAsking) return;
    setIsAsking(true);
    void answer()
      .catch(report)
      .then(() => {
        setIsAsking(false);
        setCanAsk(false);
        onSettled();
      });
  };
  return {
    canAsk,
    isAsking,
    accept: () => settle(port.accept),
    decline: () => settle(port.decline),
  };
}
