import { Tick02Icon } from "@icons";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { MetaChip } from "@/features/tasks/components/MetaChip";
import { Dock } from "@/features/tasks/components/page/Dock";
import type { AskEnding } from "@/features/tasks/model/askEnding";

/** Where an ask was answered, or that GAIA needs no answer any more, under its title. */
export function EndedChip({
  ending: { said, isAnswered },
}: {
  ending: AskEnding;
}) {
  return isAnswered ? (
    <MetaChip tone="success" icon={<Tick02Icon className="size-3.5" />}>
      {said}
    </MetaChip>
  ) : (
    <MetaChip>{said}</MetaChip>
  );
}

/** What is left to do on the page of an ask that no longer waits: go on to the next one, or back. */
export function EndedDock({
  onBack,
  onNext,
  onClose,
}: {
  onBack?: () => void;
  onNext?: () => void;
  onClose: () => void;
}) {
  return (
    <Dock onBack={onBack} onNext={onNext}>
      <GaiaButton
        variant="primary"
        onPress={onNext ?? onClose}
        className="h-10"
      >
        {onNext ? "Next" : "Back to Tasks"}
      </GaiaButton>
    </Dock>
  );
}
