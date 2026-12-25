"use client";

import { Chip, Kbd, Modal, TextArea } from "@heroui/react";
import { Cancel01Icon, UserIcon } from "@icons";
import type { TaskCreateRequest } from "@shared/api/generated";
import { toneVariants } from "@shared/cards/tone";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import {
  chipVariants,
  inputVariants,
  modalVariants,
} from "@/components/shared/controlVariants";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { shapeVariants } from "@/components/shared/shape";
import { AppIcon } from "@/features/tasks/components/AppIcon";
import { PropertyRow } from "@/features/tasks/components/PropertyRow";
import Segmented from "@/features/tasks/components/Segmented";
import { SentenceField } from "@/features/tasks/components/SentenceField";
import { GaiaMark } from "@/features/tasks/components/TaskIconTile";
import { TemplateMatch } from "@/features/tasks/components/TemplateMatch";
import WhenField from "@/features/tasks/components/WhenField";
import { useAppName } from "@/features/tasks/hooks/useAppName";
import { useWatchReading } from "@/features/tasks/hooks/useWatchReading";
import { matchTemplate } from "@/features/tasks/model/matchTemplate";
import { requestFrom } from "@/features/tasks/model/newTaskModel";
import {
  readSentence,
  type SentenceReading,
} from "@/features/tasks/model/sentenceModel";
import { deliveriesFor, deliveryOf } from "@/features/tasks/model/taskModel";
import type {
  Assignee,
  Delivery,
} from "@/features/tasks/model/taskModel.types";
import {
  templateKeys,
  templatesApi,
} from "@/features/use-cases/api/templatesApi";

/** Where GAIA's word about a task goes: straight to you, into the morning brief, or nowhere. */
const deliveryLabel = (key: Delivery, forGaia: boolean) =>
  ({
    now: forGaia ? "Right away" : "When due",
    brief: "Daily brief",
    silent: "Never",
  })[key];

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
  const appName = useAppName();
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
      <Chip.Label className="text-xs">{appName(id)}</Chip.Label>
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

/** What to say before anything is typed. */
function Examples({ onPick }: { onPick: (example: string) => void }) {
  return (
    <div className="-mx-2">
      <p className="px-2 pb-1 text-sm font-medium text-ink-muted">Try</p>
      <ul>
        {EXAMPLES.map((example) => (
          <li key={example}>
            <GaiaButton
              variant="row"
              shape="md"
              tone="muted"
              hoverTone="ink"
              inset="tight"
              onPress={() => onPick(example)}
              className="h-9 w-full min-w-0 justify-start text-sm"
            >
              <span className="truncate" title={example}>
                {example}
              </span>
            </GaiaButton>
          </li>
        ))}
      </ul>
    </div>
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
  onCreate: (request: TaskCreateRequest) => Promise<void>;
  onClose: () => void;
}) {
  const [sentence, setSentence] = useState(initialSentence);
  const [changed, setChanged] = useState<Partial<SentenceReading>>(
    initialAssignee ? { assignee: initialAssignee } : {},
  );
  const [details, setDetails] = useState("");
  const read = {
    ...readSentence(sentence, { assignee: changed.assignee }),
    ...changed,
  };
  const forGaia = read.assignee === "gaia";
  const { data: templates } = useQuery({
    queryKey: templateKeys.matching,
    queryFn: templatesApi.latest,
    staleTime: Number.POSITIVE_INFINITY,
  });
  const template = matchTemplate(read.title, templates?.templates ?? []);
  const { phase, read: readWatch, restart } = useWatchReading();
  const [isSaving, setIsSaving] = useState(false);
  const isBusy = isSaving || phase.kind === "checking";
  /** GAIA has to look at what to watch before the task can be made. */
  const needsReading = read.when.kind === "watch" && !read.when.watch;
  const makeLabel = forGaia ? "Hand to GAIA" : "Add task";
  const checkLabel = phase.kind === "checking" ? "Checking it" : "Check it";
  const submitLabel = needsReading ? checkLabel : makeLabel;
  const change = (patch: Partial<SentenceReading>) =>
    setChanged({ ...changed, ...patch });

  const type = (text: string) => {
    setSentence(text);
    // Other words are another thing to watch.
    if (read.when.kind === "watch") {
      const { when: _when, ...kept } = changed;
      setChanged(kept);
      restart();
    }
  };

  const create = async () => {
    if (!read.title || isBusy) return;
    if (needsReading) {
      // What GAIA will watch shows as the When first; pressing again makes the task.
      const when = await readWatch(sentence.trim());
      if (when) change({ when });
      return;
    }
    setIsSaving(true);
    try {
      await onCreate(requestFrom(read, forGaia ? details : ""));
    } catch {
      // The API client has said why; what was typed stays.
      setIsSaving(false);
    }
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
                onChange={type}
                onSubmit={() => void create()}
              />

              {template && <TemplateMatch template={template} />}

              {sentence.trim() ? (
                <div>
                  <PropertyRow
                    label="Who"
                    hint="Me: it goes in your to-dos and GAIA reminds you. GAIA: GAIA does it and tells you when it's done."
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
                  {(phase.kind === "question" || phase.kind === "failed") && (
                    <p className="flex gap-2 py-2 text-sm leading-5 text-warning">
                      {phase.kind === "question"
                        ? `${phase.question} Add it to your sentence.`
                        : phase.line}
                    </p>
                  )}
                  {read.priority !== "none" && (
                    <PropertyRow label="Priority">
                      <span className="text-sm text-ink capitalize">
                        {read.priority}
                      </span>
                    </PropertyRow>
                  )}
                  {(forGaia || read.when.kind !== "anytime") && (
                    <PropertyRow label={forGaia ? "Tell me" : "Remind me"}>
                      <div className="-ml-1 w-72">
                        <Segmented
                          label={forGaia ? "Tell me" : "Remind me"}
                          options={deliveriesFor(read.assignee, read.when).map(
                            (key) => ({
                              key,
                              label: deliveryLabel(key, forGaia),
                            }),
                          )}
                          value={deliveryOf(read)}
                          onChange={(delivery) => change({ delivery })}
                        />
                      </div>
                    </PropertyRow>
                  )}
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
                          tone: "ink",
                          className:
                            "mt-3 block w-full resize-none text-sm leading-6",
                        }),
                      })}
                    />
                  )}
                </div>
              ) : (
                <Examples onPick={setSentence} />
              )}
            </div>

            <div className="flex items-center justify-between gap-3 border-t border-line px-5 py-3">
              <span className="flex items-center gap-2 text-sm text-ink-faint">
                <Kbd className="text-xs">Enter</Kbd>
                adds it. Who and when fill in as you type.
              </span>
              <GaiaButton
                variant="primary"
                size="sm"
                isDisabled={!read.title}
                isPending={isBusy}
                onPress={() => void create()}
                className="shrink-0 gap-2 text-sm font-medium"
              >
                {submitLabel}
              </GaiaButton>
            </div>
          </Modal.Dialog>
        </Modal.Container>
      </Modal.Backdrop>
    </Modal>
  );
}
