import type { PurchasePhase } from "@gaia/shared/billing";
import { useRouter } from "expo-router";
import { useState } from "react";
import { PageSheet } from "@/ui/PageSheet";
import { PurchaseProgress } from "./PurchaseProgress";

type Answer = Exclude<
  PurchasePhase,
  { name: "idle" | "opening" | "failed" | "done" }
>;

function answerIn(phase: PurchasePhase): Answer | null {
  switch (phase.name) {
    case "idle":
    case "opening":
    case "failed":
    case "done":
      return null;
    default:
      return phase;
  }
}

interface PurchaseSheetProps {
  phase: PurchasePhase;
  onDismiss: () => void;
}

/** What a purchase is waiting for, over the plans, for as long as it is. */
export function PurchaseSheet({ phase, onDismiss }: PurchaseSheetProps) {
  const router = useRouter();
  const answer = answerIn(phase);
  // Kept while the sheet slides away, so it does not empty on its way out.
  const [shown, setShown] = useState(answer);
  if (answer && answer !== shown) setShown(answer);
  return (
    <PageSheet isOpen={answer !== null} onClose={onDismiss}>
      {shown ? (
        <PurchaseProgress
          phase={shown}
          onDone={onDismiss}
          onOpen={(screen) => {
            onDismiss();
            // Over what is underneath, which the person comes back to.
            router.push(screen);
          }}
        />
      ) : null}
    </PageSheet>
  );
}
