"use client";

import { Dropdown } from "@heroui/react";
import {
  Comment01Icon,
  Delete02Icon,
  MoreHorizontalIcon,
  Notification01Icon,
  PauseIcon,
  PlayIcon,
  Share01Icon,
  StopCircleIcon,
} from "@icons";
import { type ComponentType, useState } from "react";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { shapeVariants } from "@/components/shared/shape";
import { tasksApi } from "@/features/tasks/api/tasksApi";
import AppTrouble from "@/features/tasks/components/AppTrouble";
import TaskAsk, { type AskAnswer } from "@/features/tasks/components/TaskAsk";
import TaskFacts from "@/features/tasks/components/TaskFacts";
import { TaskHead } from "@/features/tasks/components/TaskHead";
import TaskMore from "@/features/tasks/components/TaskMore";
import { TaskOffer } from "@/features/tasks/components/TaskOffer";
import TaskRecord from "@/features/tasks/components/TaskRecord";
import TaskSubtasks from "@/features/tasks/components/TaskSubtasks";
import WatchTrouble from "@/features/tasks/components/WatchTrouble";
import { useTaskChat } from "@/features/tasks/hooks/useTaskChat";
import { useTaskEdits } from "@/features/tasks/hooks/useTaskEdits";
import { useTaskActions } from "@/features/tasks/hooks/useTasks";
import { offLabel } from "@/features/tasks/model/statusModel";
import { isRepeating } from "@/features/tasks/model/taskModel";
import type { Task } from "@/features/tasks/model/taskModel.types";
import { toast } from "@/lib/toast";

interface TaskPanelProps {
  /** The task as its row or its last reading has it. */
  saved: Task;
  onOpen: (task: { id: string }) => void;
  onDeleted: () => void;
}

interface MenuAction {
  key: string;
  label: string;
  Icon: ComponentType<{ className?: string }>;
  isDanger?: boolean;
  onPress?: () => void;
}

/** Your own dated to-do with nothing in it that a reminder would hide. */
const canBeReminder = (task: Task) =>
  task.assignee === "you" &&
  !task.isReminder &&
  task.state !== "done" &&
  task.when.kind !== "anytime" &&
  !task.body &&
  task.checklist.length === 0;

/** Puts a task on Explore for others to copy, or takes it off. */
async function switchPublished(task: Task) {
  if (task.isPublished) {
    await tasksApi.unpublish(task.id);
    toast.info("Unpublished", {
      description: "Tasks people already made from it keep working.",
    });
    return;
  }
  await tasksApi.publish(task.id);
  toast.success("Published to Explore", {
    description: "People can find it and make their own copy.",
  });
}

/** The "..." menu: Stop for a one-off GAIA task, Disable for a repeating one, Delete for all. */
function taskMenu(
  task: Task,
  {
    update,
    resume,
    remove,
    togglePublished,
  }: {
    update: (patch: Partial<Task>) => void;
    resume: () => void;
    remove: () => void;
    togglePublished: () => void;
  },
): MenuAction[] {
  const isGaia = task.assignee === "gaia";
  const isOff = task.state === "paused";
  const repeats = isRepeating(task.when);
  const stop = () => update({ state: "paused" });
  const actions: MenuAction[] = [];
  // Stopping leaves the task where it is; GAIA just stops working on it.
  if (isGaia && !repeats && !task.isOnDemand && task.state !== "done")
    actions.push(
      isOff
        ? { key: "resume", label: "Resume", Icon: PlayIcon, onPress: resume }
        : { key: "stop", label: "Stop", Icon: StopCircleIcon, onPress: stop },
    );
  if (isGaia && repeats && !task.pauseReason)
    actions.push(
      isOff
        ? { key: "enable", label: "Enable", Icon: PlayIcon, onPress: resume }
        : { key: "disable", label: "Disable", Icon: PauseIcon, onPress: stop },
    );
  // One GAIA set up itself is on Explore already, or belongs to nobody else.
  if (isGaia && repeats && !task.isByGaia)
    actions.push({
      key: "publish",
      label: task.isPublished ? "Unpublish" : "Publish to Explore",
      Icon: Share01Icon,
      onPress: togglePublished,
    });
  if (canBeReminder(task))
    actions.push({
      key: "reminder",
      label: "Make it a reminder",
      Icon: Notification01Icon,
      onPress: () => update({ isReminder: true }),
    });
  actions.push({
    key: "delete",
    label: "Delete",
    Icon: Delete02Icon,
    isDanger: true,
    onPress: remove,
  });
  return actions;
}

/** What each answer to an ask sends. */
const send = (task: Task, answer: AskAnswer) =>
  answer.kind === "reply"
    ? tasksApi.answer(task.id, answer.text)
    : tasksApi.decide(task.ask?.id ?? "", answer.kind);

/**
 * Every task in the sidebar, the same way: its name, what it is, when, and the
 * rest. Yours leads with a checkbox; GAIA's leads with its icon and keeps a record.
 */
export default function TaskPanel({
  saved,
  onOpen,
  onDeleted,
}: TaskPanelProps) {
  const { task, update } = useTaskEdits(saved);
  const { toggleDone, remove, refresh, keep } = useTaskActions();
  const openChat = useTaskChat();
  const [isBusy, setIsBusy] = useState(false);
  // A watch's fix can open the When editor from outside its row.
  const [isWhenOpen, setIsWhenOpen] = useState(false);

  const isYours = task.assignee === "you";
  const isDone = task.state === "done";
  const isOff = task.state === "paused";
  // Switched off by you, not paused by GAIA.
  const isSwitchedOff = isOff && !task.pauseReason;
  const repeats = isRepeating(task.when);

  /** Does one thing at a time; the API client says why when it can't. */
  const act = async (action: () => Promise<unknown>) => {
    if (isBusy) return;
    setIsBusy(true);
    try {
      await action();
    } catch {
      await refresh();
    } finally {
      setIsBusy(false);
    }
  };

  const resume = () => update({ state: repeats ? "standing" : "running" });
  const ask = (text?: string) => void act(() => openChat(task, text));
  const togglePublished = () =>
    void act(async () => {
      await switchPublished(task);
      await refresh();
    });
  const menu = taskMenu(task, {
    update,
    resume,
    remove: () =>
      void act(async () => {
        await remove(task);
        onDeleted();
      }),
    togglePublished,
  });
  // GAIA's offer on a to-do becomes a task GAIA owns, filed under the to-do.
  const acceptOffer = (offer: string) =>
    void act(async () => {
      await tasksApi.create({
        title: offer,
        assignee: "gaia",
        parent_id: task.id,
        starts_now: true,
      });
      update({ offer: undefined });
      await refresh();
    });

  return (
    <div className="group/panel flex h-full flex-col">
      <div className="min-h-0 flex-1 space-y-4 overflow-y-auto px-6 pt-2 pb-6 wrap-anywhere">
        <TaskHead task={task} update={update} />

        {isSwitchedOff && (
          <div className="flex items-center justify-between gap-3 rounded-xl bg-white/[0.05] py-1.5 pr-1.5 pl-3">
            <p className="text-sm text-zinc-300">{offLabel(task)}</p>
            <GaiaButton
              size="sm"
              variant="default-solid"
              tone="strong"
              onPress={resume}
            >
              {repeats ? "Enable" : "Resume"}
            </GaiaButton>
          </div>
        )}

        {!isDone && (
          <TaskAsk
            task={task}
            isAnswering={isBusy}
            onAnswer={(answer) =>
              void act(async () => {
                await send(task, answer);
                await refresh();
              })
            }
          />
        )}

        <AppTrouble task={task} onAsk={ask} />

        <WatchTrouble
          task={task}
          onRetry={() => update({ when: { ...task.when } })}
          onChangeWatch={() => setIsWhenOpen(true)}
          onStop={() => update({ state: "paused" })}
          onAsk={ask}
        />

        <div>
          <TaskFacts
            task={task}
            update={update}
            onOpen={onOpen}
            isWhenOpen={isWhenOpen}
            onWhenOpenChange={setIsWhenOpen}
          />

          <TaskMore task={task} update={update} onOpen={onOpen} />
        </div>

        <div className="space-y-3 border-t border-white/[0.06] pt-3 empty:hidden">
          {!task.isReminder && (
            <TaskSubtasks
              task={task}
              update={update}
              onOpen={onOpen}
              onToggleDone={(child) => void toggleDone(child)}
            />
          )}

          {!isYours && <TaskRecord task={task} update={update} />}
        </div>

        {task.isByGaia && (
          <div className="flex items-center justify-between gap-3">
            <p className="text-[13px] text-zinc-500">Set up by GAIA</p>
            <GaiaButton
              size="sm"
              variant="text"
              inset="none"
              tone="faint"
              hoverTone="bright"
              isDisabled={isBusy}
              onPress={() =>
                void act(async () => keep(await tasksApi.reset(task.id)))
              }
              className="h-7 min-w-0 text-[13px]"
            >
              Reset to how it was
            </GaiaButton>
          </div>
        )}
      </div>

      {isYours && !isDone && task.offer && (
        <TaskOffer
          offer={task.offer}
          onAccept={() => task.offer && acceptOffer(task.offer)}
          onDismiss={() => update({ offer: undefined })}
        />
      )}

      <div className="flex items-center gap-2 p-3">
        {!isYours && !isOff && (repeats || task.isOnDemand) && (
          <GaiaButton
            size="sm"
            variant="default-soft"
            isDisabled={isBusy || task.state === "running"}
            onPress={() =>
              void act(async () => keep(await tasksApi.run(task.id)))
            }
            className="text-[13px]"
          >
            <PlayIcon className="size-4" />
            Run now
          </GaiaButton>
        )}
        {!isYours && (
          <GaiaButton
            size="sm"
            variant="quiet"
            tone="muted"
            hoverTone="bright"
            onPress={() => ask()}
            className="text-[13px]"
          >
            <Comment01Icon className="size-4" />
            Open chat
          </GaiaButton>
        )}
        <Dropdown>
          <GaiaButton
            isIconOnly
            size="sm"
            variant="quiet"
            tone="muted"
            aria-label="Task actions"
            className="ml-auto"
          >
            <MoreHorizontalIcon className="size-4" />
          </GaiaButton>
          <Dropdown.Popover
            placement="top end"
            offset={7}
            className={shapeVariants({ shape: "lg" })}
          >
            <Dropdown.Menu aria-label="Task actions">
              {menu.map((action) => (
                <Dropdown.Item
                  key={action.key}
                  id={action.key}
                  textValue={action.label}
                  variant={action.isDanger ? "danger" : "default"}
                  onAction={action.onPress}
                  className="gap-2"
                >
                  <action.Icon className="size-4" />
                  {action.label}
                </Dropdown.Item>
              ))}
            </Dropdown.Menu>
          </Dropdown.Popover>
        </Dropdown>
      </div>
    </div>
  );
}
