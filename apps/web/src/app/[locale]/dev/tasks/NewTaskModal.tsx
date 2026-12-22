"use client";

import { Chip, Kbd, Modal, TextArea } from "@heroui/react";
import { Cancel01Icon, UserIcon } from "@icons";
import { useState } from "react";

import {
  chipVariants,
  inputVariants,
  modalVariants,
} from "@/components/shared/controlVariants";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { shapeVariants } from "@/components/shared/shape";
import { toneVariants } from "@/components/shared/tone";
import { matchTemplate } from "../explore/matchTemplate";
import { appName } from "../marketplace/appModel";
import { AppIcon } from "./AppIcon";
import { blankTask } from "./NewTask";
import { PropertyRow } from "./PropertyRow";
import Segmented from "./Segmented";
import { SentenceField } from "./SentenceField";
import { readSentence, type SentenceReading } from "./sentenceModel";
import { GaiaMark } from "./TaskIconTile";
import { TemplateMatch } from "./TemplateMatch";
import {
  type Assignee,
  type Delivery,
  isRepeating,
  type Task,
} from "./taskModel";
import WhenField from "./WhenField";

/** Where a new GAIA task starts: repeating, watching, waiting for its date, or at work now. */
function firstState(task: Task): Pick<Task, "state" | "status"> {
  if (task.assignee === "you") return { state: "open" };
  if (isRepeating(task.when)) return { state: "standing" };
  if (task.when.kind === "watch") return { state: "waiting" };
  if (task.when.kind === "at") return { state: "scheduled" };
  return { state: "running", status: "Getting started" };
}

/** Where GAIA's word about a task goes: straight to you, into the morning brief, or nowhere. */
const deliveryOptions = (
  forGaia: boolean,
): { key: Delivery; label: string }[] => [
  { key: "now", label: forGaia ? "Right away" : "When due" },
  { key: "brief", label: "Daily brief" },
  { key: "silent", label: "Never" },
];

const WHO: { key: Assignee; label: string; icon: React.ReactNode }[] = [
  { key: "you", label: "Me", icon: <UserIcon className="size-4" /> },
  { key: "gaia", label: "GAIA", icon: <GaiaMark size={14} /> },
];

/** One of each shape a task can take: a repeat, a date, an app event, a watch. */
const EXAMPLES = [
  "Every weekday at 8am, summarise my unread Gmail",
  "Call the dentist tomorrow at 10, urgent",
  "Whenever I get an email from my landlord, add it to Notion",
  "Tell me when the Billy bookcase at IKEA drops under $50",
];

/** An app GAIA will use, with a way to take it off. */
function AppChip({ id, onRemove }: { id: string; onRemove: () => void }) {
  return (
    <Chip
      size="sm"
      className={chipVariants({
        status: "default",
        inset: "compact",
        className: shapeVariants({ shape: "sm", className: "h-7 gap-1.5" }),
      })}
    >
      <AppIcon id={id} size={16} />
      <Chip.Label className="text-[13px]">{appName(id)}</Chip.Label>
      <GaiaButton
        isIconOnly
        size="sm"
        variant="quiet"
        aria-label={`Don't use ${appName(id)}`}
        onPress={onRemove}
        className="size-5 min-w-0"
      >
        <Cancel01Icon className="size-3" />
      </GaiaButton>
    </Chip>
  );
}

/**
 * A new task in one sentence. GAIA reads who does it, when and which apps from what
 * you typed and shows each as a row you can change; a change you make sticks while
 * you keep typing.
 */
export default function NewTaskModal({
  initialAssignee,
  initialSentence = "",
  onCreate,
  onClose,
}: {
  /** Set when opened from a section, so the sentence can't move it. */
  initialAssignee?: Assignee;
  /** Words already typed elsewhere, as Explore's search hands them over. */
  initialSentence?: string;
  onCreate: (task: Task) => void;
  onClose: () => void;
}) {
  const [sentence, setSentence] = useState(initialSentence);
  const [changed, setChanged] = useState<Partial<SentenceReading>>(
    initialAssignee ? { assignee: initialAssignee } : {},
  );
  const [details, setDetails] = useState("");
  const read = { ...readSentence(sentence), ...changed };
  const forGaia = read.assignee === "gaia";
  const template = matchTemplate(read.title);
  const change = (patch: Partial<SentenceReading>) =>
    setChanged({ ...changed, ...patch });

  const create = () => {
    if (!read.title) return;
    const task: Task = {
      ...blankTask(read.assignee),
      title: read.title,
      assignee: read.assignee,
      when: read.when,
      integrations: read.integrations,
      priority: read.priority,
      delivery: read.delivery,
      // GAIA works from the brief; with none written, the sentence is the brief.
      instructions: forGaia ? details.trim() || sentence.trim() : undefined,
    };
    onCreate({ ...task, ...firstState(task) });
  };

  return (
    <Modal isOpen onOpenChange={(isOpen) => !isOpen && onClose()}>
      <Modal.Backdrop>
        <Modal.Container placement="center" size="lg">
          <Modal.Dialog
            aria-label="New task"
            className={modalVariants({ inset: "none" })}
          >
            <div className="space-y-4 px-5 pt-5 pb-4">
              <SentenceField
                value={sentence}
                marks={changed.assignee === "you" ? [] : read.marks}
                onChange={setSentence}
                onSubmit={create}
              />

              {template && <TemplateMatch template={template} />}

              {sentence.trim() ? (
                <div>
                  <PropertyRow
                    label="Who"
                    hint="Me: it goes on your plate and GAIA reminds you. GAIA: GAIA does it and tells you when it's done."
                  >
                    <div className="-ml-1">
                      <Segmented
                        label="Who does it"
                        options={WHO}
                        value={read.assignee}
                        onChange={(assignee) => change({ assignee })}
                      />
                    </div>
                  </PropertyRow>
                  <WhenField
                    when={read.when}
                    onChange={(when) => change({ when })}
                    forGaia={forGaia}
                  />
                  {read.priority !== "none" && (
                    <PropertyRow label="Priority">
                      <span className="text-sm text-zinc-200 capitalize">
                        {read.priority}
                      </span>
                    </PropertyRow>
                  )}
                  <PropertyRow label={forGaia ? "Tell me" : "Remind me"}>
                    <div className="-ml-1 w-72">
                      <Segmented
                        label={forGaia ? "Tell me" : "Remind me"}
                        options={deliveryOptions(forGaia)}
                        value={read.delivery}
                        onChange={(delivery) => change({ delivery })}
                      />
                    </div>
                  </PropertyRow>
                  {forGaia && read.integrations.length > 0 && (
                    <PropertyRow label="Apps">
                      <div className="flex flex-wrap gap-1.5">
                        {read.integrations.map((id) => (
                          <AppChip
                            key={id}
                            id={id}
                            onRemove={() =>
                              change({
                                integrations: read.integrations.filter(
                                  (app) => app !== id,
                                ),
                              })
                            }
                          />
                        ))}
                      </div>
                    </PropertyRow>
                  )}
                  {forGaia && (
                    <TextArea
                      aria-label="Anything GAIA should know"
                      value={details}
                      onChange={(event) => setDetails(event.target.value)}
                      placeholder="Anything GAIA should know? (optional)"
                      rows={3}
                      className={inputVariants({
                        variant: "filled",
                        placeholder: "faint",
                        className: toneVariants({
                          tone: "strong",
                          className:
                            "mt-3 block w-full resize-none text-sm leading-6",
                        }),
                      })}
                    />
                  )}
                </div>
              ) : (
                <div className="-mx-2">
                  <p className="px-2 pb-1 text-[13px] font-medium text-zinc-400">
                    Try
                  </p>
                  <ul>
                    {EXAMPLES.map((example) => (
                      <li key={example}>
                        <GaiaButton
                          variant="row"
                          shape="md"
                          tone="muted"
                          hoverTone="bright"
                          inset="tight"
                          onPress={() => setSentence(example)}
                          className="h-9 w-full min-w-0 justify-start text-sm"
                        >
                          <span className="truncate">{example}</span>
                        </GaiaButton>
                      </li>
                    ))}
                  </ul>
                </div>
              )}
            </div>

            <div className="flex items-center justify-between gap-3 bg-zinc-950/40 px-5 py-3">
              <span className="flex items-center gap-2 text-[13px] text-zinc-500">
                <Kbd className="text-[13px]">Enter</Kbd>
                adds it. Who and when fill in as you type.
              </span>
              <GaiaButton
                variant="primary"
                size="sm"
                isDisabled={!read.title}
                onPress={create}
                className="shrink-0 gap-2 text-[13px] font-medium"
              >
                {forGaia ? "Hand to GAIA" : "Add task"}
              </GaiaButton>
            </div>
          </Modal.Dialog>
        </Modal.Container>
      </Modal.Backdrop>
    </Modal>
  );
}
