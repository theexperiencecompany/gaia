"use client";

import { Input, TextArea } from "@heroui/react";
import { UserIcon } from "@icons";
import { useRef, useState } from "react";

import { inputVariants } from "@/components/shared/controlVariants";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { toneVariants } from "@/components/shared/tone";
import { blankTask } from "./NewTask";
import { PropertyRow } from "./PropertyRow";
import Segmented from "./Segmented";
import { GaiaMark } from "./TaskIconTile";
import { type Assignee, isRepeating, type Task } from "./taskModel";
import { useFocusAfterMenu } from "./useFocusAfterMenu";
import WhenField from "./WhenField";

/** Where a new GAIA task starts: repeating, watching, waiting for its date, or at work now. */
function firstState(task: Task): Pick<Task, "state" | "status"> {
  if (task.assignee === "you") return { state: "open" };
  if (isRepeating(task.when)) return { state: "standing" };
  if (task.when.kind === "watch") return { state: "waiting" };
  if (task.when.kind === "at") return { state: "scheduled" };
  return { state: "running", status: "Getting started" };
}

const WHO: { key: Assignee; label: string; icon: React.ReactNode }[] = [
  { key: "you", label: "Me", icon: <UserIcon className="size-4" /> },
  { key: "gaia", label: "GAIA", icon: <GaiaMark size={14} /> },
];

/**
 * A new task, written the way you think of it: what needs doing first, then who
 * does it and when. For GAIA it can say more about how; nothing else is asked.
 */
export default function NewTaskPanel({
  initialAssignee,
  onCreate,
}: {
  initialAssignee: Assignee;
  onCreate: (task: Task) => void;
}) {
  const [draft, setDraft] = useState<Task>(() => blankTask(initialAssignee));
  const update = (patch: Partial<Task>) => setDraft({ ...draft, ...patch });
  const name = useRef<HTMLInputElement>(null);
  useFocusAfterMenu(name);
  const forGaia = draft.assignee === "gaia";
  const details = draft.instructions?.trim() ?? "";
  // A watch's sentence names the task well enough when nothing else does.
  const title =
    draft.title.trim() ||
    details.split("\n")[0] ||
    (draft.when.watch?.sentence ?? "");

  const setWho = (assignee: Assignee) =>
    update({
      assignee,
      // Your to-dos can't wait on an app event or watch something; those stay GAIA's.
      ...(assignee === "you" &&
        (draft.when.kind === "event" || draft.when.kind === "watch") && {
          when: { kind: "anytime" },
        }),
    });

  const create = () => {
    if (!title) return;
    onCreate({
      ...draft,
      title,
      // GAIA works from the brief; with none written, the title is the brief.
      instructions: forGaia ? details || title : undefined,
      ...firstState(draft),
    });
  };

  return (
    <div className="flex h-full flex-col">
      <div className="flex-1 space-y-5 overflow-y-auto px-6 pt-2 pb-6">
        <Input
          ref={name}
          aria-label="What needs doing"
          value={draft.title}
          onChange={(event) => update({ title: event.target.value })}
          onKeyDown={(event) => {
            if (event.key === "Enter") create();
          }}
          placeholder="What needs doing?"
          className={inputVariants({
            variant: "inline",
            placeholder: "subtle",
            className: toneVariants({
              tone: "strong",
              className: "w-full text-2xl leading-8 font-medium",
            }),
          })}
        />

        <div>
          <PropertyRow
            label="Who"
            hint="Me: it goes on your list and GAIA reminds you. GAIA: GAIA does it and tells you when it's done."
          >
            <div className="w-full">
              <Segmented
                label="Who does it"
                options={WHO}
                value={draft.assignee}
                onChange={setWho}
              />
            </div>
          </PropertyRow>
          <WhenField
            when={draft.when}
            onChange={(when) => update({ when })}
            forGaia={forGaia}
          />
        </div>

        {forGaia && (
          <TextArea
            aria-label="How should GAIA do it"
            value={draft.instructions ?? ""}
            onChange={(event) => update({ instructions: event.target.value })}
            placeholder="Anything GAIA should know? (optional)"
            rows={4}
            className={inputVariants({
              variant: "filled",
              placeholder: "faint",
              className: toneVariants({
                tone: "strong",
                className: "block w-full resize-none text-sm leading-6",
              }),
            })}
          />
        )}
      </div>
      <div className="p-3">
        <GaiaButton
          variant="primary"
          fullWidth
          isDisabled={!title}
          onPress={create}
          className="font-medium"
        >
          {forGaia ? "Hand to GAIA" : "Add task"}
        </GaiaButton>
      </div>
    </div>
  );
}
