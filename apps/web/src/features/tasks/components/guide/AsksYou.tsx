import { surfaceVariants } from "@shared/cards/surface";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { DraftMail } from "@/features/tasks/components/asks/DraftMail";
import { REMINDER } from "@/features/tasks/model/guideTasks";

/** The mail GAIA wrote, waiting for your yes. */
export function AsksYou() {
  return (
    <div
      className={surfaceVariants({
        tone: "panel",
        className: "@container w-full space-y-4 text-base leading-6",
      })}
    >
      <DraftMail draft={REMINDER} facts={[]} />
      <div className="flex gap-2">
        <GaiaButton variant="primary">Send to Tom</GaiaButton>
        <GaiaButton variant="default-soft">Don't send</GaiaButton>
      </div>
    </div>
  );
}
