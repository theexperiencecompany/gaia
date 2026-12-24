import { useEffect, useState } from "react";
import { MainButton } from "@/ui/MainButton";
import { StepFrame } from "./StepFrame";

/** Long enough that nobody on a normal connection reads it. */
const SLOW_MS = 4000;

interface WaitingStepProps {
  titleTop: number;
  title: string;
  line: string;
  /** Said instead of the line when it takes long. */
  slowLine?: string;
  /** Present once it went wrong. */
  retry?: { label: string; onPress: () => void; testID: string };
}

/** GAIA is busy with something they are waiting for, or it failed and they can try again. */
export function WaitingStep({
  titleTop,
  title,
  line,
  slowLine,
  retry,
}: WaitingStepProps) {
  const [isSlow, setIsSlow] = useState(false);
  useEffect(() => {
    const timer = setTimeout(() => setIsSlow(true), SLOW_MS);
    return () => clearTimeout(timer);
  }, []);
  return (
    <StepFrame
      titleTop={titleTop}
      title={title}
      line={isSlow && slowLine && !retry ? slowLine : line}
      footer={
        retry ? (
          <MainButton
            testID={retry.testID}
            label={retry.label}
            onPress={retry.onPress}
          />
        ) : null
      }
    />
  );
}
