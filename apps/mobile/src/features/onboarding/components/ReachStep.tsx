import { MainButton } from "@/ui/MainButton";
import { useReach } from "../hooks/useReach";
import type { ReachPort } from "../onboarding-ports.types";
import { REACTIONS } from "../reactions";
import { useStage } from "../stage";
import { WORDS } from "../words";
import { ExampleNotifications } from "./ExampleNotifications";
import { QuietButton } from "./QuietButton";
import { StepFrame } from "./StepFrame";

interface ReachStepProps {
  titleTop: number;
  reach: ReachPort;
  /** What this person calls their GAIA. */
  name: string;
  examples: readonly string[];
  onDone: () => void;
}

/** Whether GAIA may send notifications. Yes opens the system's own prompt, which it shows only once. */
export function ReachStep({
  titleTop,
  reach: port,
  name,
  examples,
  onDone,
}: ReachStepProps) {
  const { react } = useStage();
  const { canAsk, isAsking, accept, decline } = useReach(port, onDone);
  // The phone is still finding out whether there is anything to ask.
  if (canAsk === null) return null;
  return (
    <StepFrame
      titleTop={titleTop}
      title={WORDS.reach.title}
      line={WORDS.reach.line}
      footer={
        isAsking ? null : (
          <>
            <MainButton
              testID="onboarding-reach-yes"
              label={WORDS.reach.go}
              onPress={() => {
                react(REACTIONS.kept);
                accept();
              }}
            />
            <QuietButton
              testID="onboarding-reach-no"
              label={WORDS.reach.no}
              onPress={() => {
                react(REACTIONS.later);
                decline();
              }}
            />
          </>
        )
      }
    >
      <ExampleNotifications
        name={name}
        examples={examples}
        onArrive={() => {
          if (!isAsking) react(REACTIONS.notified);
        }}
      />
    </StepFrame>
  );
}
