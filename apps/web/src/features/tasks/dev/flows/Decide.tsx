"use client";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { useFlowNotes } from "@/features/tasks/dev/flows/flowNotes";
import { MomentNote } from "@/features/tasks/dev/flows/MomentNote";
import { decisionOf } from "@/features/tasks/dev/flows/states";

const CHOICES = ["Fix it", "Leave it"];

/** Whether to fix one gap, and in what way if not as proposed. */
export function Decide({ id }: { id: string }) {
  const chosen = useFlowNotes(({ notes }) => notes[decisionOf(id)]);
  const write = useFlowNotes((state) => state.write);
  return (
    <div className="space-y-2">
      <div className="flex gap-2">
        {CHOICES.map((choice) => (
          <GaiaButton
            key={choice}
            variant={chosen === choice ? "primary" : "default-soft"}
            onPress={() =>
              void write(decisionOf(id), chosen === choice ? "" : choice)
            }
            className="h-11 flex-1"
          >
            {choice}
          </GaiaButton>
        ))}
      </div>
      <MomentNote id={`states/${id}`} label="Or do it another way" />
    </div>
  );
}
