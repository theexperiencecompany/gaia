"use client";

import { TextArea } from "@heroui/react";
import {
  ChatQuestion01Icon,
  Comment01Icon,
  PlayIcon,
  RefreshIcon,
  Tick02Icon,
} from "@icons";
import { toneVariants } from "@shared/cards/tone";
import { type ReactNode, useState } from "react";

import { inputVariants } from "@/components/shared/controlVariants";
import { GaiaButton } from "@/components/shared/GaiaButton";
import MarkdownRenderer from "@/features/chat/components/interface/MarkdownRenderer";
import {
  AskFrame,
  type AskPlace,
} from "@/features/tasks/components/asks/AskFrame";
import { InboxDesk } from "@/features/tasks/components/inbox/InboxDesk";
import { Dock } from "@/features/tasks/components/page/Dock";
import { TaskMenu } from "@/features/tasks/components/page/TaskMenu";
import { TaskSettings } from "@/features/tasks/components/page/TaskSettings";
import { TaskStory } from "@/features/tasks/components/page/TaskStory";
import { ReminderChip } from "@/features/tasks/components/ReminderChip";
import { Section } from "@/features/tasks/components/Section";
import TaskCheckbox from "@/features/tasks/components/TaskCheckbox";
import TaskIcon from "@/features/tasks/components/TaskIcon";
import TaskNote from "@/features/tasks/components/TaskNote";
import { TaskOffer } from "@/features/tasks/components/TaskOffer";
import TaskSubtasks from "@/features/tasks/components/TaskSubtasks";
import { useAskKeys } from "@/features/tasks/hooks/useAskKeys";
import { useSeenFailure } from "@/features/tasks/hooks/useSeenFailure";
import {
  type TaskPageState,
  useTaskPage,
} from "@/features/tasks/hooks/useTaskPage";
import { filledSections } from "@/features/tasks/model/filledSections";
import { isRepeating } from "@/features/tasks/model/taskModel";
import type { Task } from "@/features/tasks/model/taskModel.types";
import { cn } from "@/lib/utils";

/** GAIA's notes, the one file of its own a person reads; its activity log repeats the runs above. */
const notesOf = (task: Task) =>
  filledSections(task.notes.find((note) => note.kind === "canvas")?.body ?? "");

/** A task's name as its page's title, written in where it stands, after its tick or its icon. */
function Title({ task, update }: Pick<TaskPageState, "task" | "update">) {
  const isDone = task.state === "done";
  return (
    <span className="flex items-start gap-4">
      <span className="flex size-8 shrink-0 items-center justify-center">
        {task.assignee === "you" ? (
          <TaskCheckbox
            label={isDone ? "Reopen" : "Mark done"}
            isSelected={isDone}
            priority={task.priority}
            onChange={(done) => update({ state: done ? "done" : "open" })}
          />
        ) : (
          <TaskIcon task={task} onChange={(icon) => update({ icon })} />
        )}
      </span>
      <TextArea
        aria-label="Title"
        placeholder="Task name"
        dir="auto"
        value={task.title}
        onChange={(event) => update({ title: event.target.value })}
        rows={1}
        className={inputVariants({
          variant: "inline",
          className: toneVariants({
            tone: isDone ? "faint" : "strong",
            className: cn(
              "field-sizing-content block w-full min-w-0 flex-1 resize-none text-2xl leading-8 font-medium",
              isDone && "line-through decoration-line-strong",
            ),
          }),
        })}
      />
    </span>
  );
}

/** The one thing you would most likely do with a task from its page. */
function MainAction({
  page: { task, isBusy, update, run, resume, askNow },
}: {
  page: TaskPageState;
}) {
  const button = (
    label: string,
    onPress: () => void,
    icon?: ReactNode,
    variant: "primary" | "raised-ghost" = "primary",
  ) => (
    <GaiaButton
      variant={variant}
      isPending={isBusy}
      isDisabled={task.state === "running"}
      onPress={onPress}
      className="h-10"
    >
      {icon}
      {label}
    </GaiaButton>
  );
  if (task.failure)
    return button("Try again", run, <RefreshIcon className="size-4.5" />);
  if (task.asksAgainAt)
    return button(
      "Ask me now",
      askNow,
      <ChatQuestion01Icon className="size-4.5" />,
    );
  const play = <PlayIcon className="size-4.5" />;
  if (task.assignee === "you")
    return task.state === "done"
      ? button("Reopen", () => update({ state: "open" }), null, "raised-ghost")
      : button(
          "Mark done",
          () => update({ state: "done" }),
          <Tick02Icon className="size-4.5" />,
        );
  if (task.state === "paused") return button("Resume", resume, play);
  if (task.state === "scheduled" && task.when.kind === "at")
    return button("Start now", run, play);
  if (isRepeating(task.when) || task.isOnDemand)
    return button("Run now", run, play);
  return null;
}

/** Any task that asks nothing of you, on a page of its own: what it is, what came of it, and how it is set. */
export function TaskPage({
  saved,
  place,
  onOpen,
  onClose,
}: {
  /** The task as its row or its last reading has it. */
  saved: Task;
  place: AskPlace;
  onOpen: (task: { id: string }) => void;
  onClose: () => void;
}) {
  const page = useTaskPage(saved, onClose);
  const { task, update } = page;
  const [isWhenOpen, setIsWhenOpen] = useState(false);
  const isYours = task.assignee === "you";
  const notes = notesOf(task);
  useAskKeys({ onBack: place.onBack, onNext: place.onNext });
  useSeenFailure(task);

  return (
    <AskFrame
      place={place}
      heading={<Title task={task} update={update} />}
      settings={
        // Level with the title, which stands after its tick or icon.
        <div className="pt-3 pl-12">
          <TaskSettings
            page={page}
            isWhenOpen={isWhenOpen}
            onWhenOpen={setIsWhenOpen}
            onOpen={onOpen}
          />
        </div>
      }
      onClose={onClose}
      dock={
        <Dock onBack={place.onBack} onNext={place.onNext}>
          <MainAction page={page} />
          {!isYours && (
            <GaiaButton
              variant="raised-ghost"
              onPress={() => page.ask()}
              className="h-10"
            >
              <Comment01Icon className="size-4.5" />
              Open chat
            </GaiaButton>
          )}
          <TaskMenu task={task} actions={page} />
        </Dock>
      }
    >
      {isYours ? (
        <div className="pl-12">
          {task.isReminder ? (
            <ReminderChip onPress={() => update({ isReminder: false })} />
          ) : (
            task.body !== undefined && (
              <TaskNote
                label="Description"
                placeholder="Add a note"
                value={task.body}
                onChange={(body) => update({ body })}
              />
            )
          )}
        </div>
      ) : (
        <TaskStory task={task} update={update}>
          {task.isInbox && <InboxDesk />}
        </TaskStory>
      )}

      {!task.isReminder && (isYours || task.checklist.length > 0) && (
        <div className="pl-12">
          <TaskSubtasks
            task={task}
            update={update}
            onOpen={onOpen}
            onToggleDone={(child) => void page.toggleDone(child)}
          />
        </div>
      )}

      {isYours && task.state !== "done" && task.offer && (
        <TaskOffer
          offer={task.offer}
          onAccept={() => task.offer && page.acceptOffer(task.offer)}
          onDismiss={() => update({ offer: undefined })}
        />
      )}

      {notes && (
        <Section title="GAIA's notes">
          <MarkdownRenderer content={notes} className="text-sm leading-6" />
        </Section>
      )}
    </AskFrame>
  );
}
