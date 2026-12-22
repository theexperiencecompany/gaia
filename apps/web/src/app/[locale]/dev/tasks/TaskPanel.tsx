"use client";

import { Dropdown, TextArea } from "@heroui/react";
import {
  Comment01Icon,
  Delete02Icon,
  MoreHorizontalIcon,
  PauseIcon,
  PlayIcon,
  Share01Icon,
  StopCircleIcon,
} from "@icons";
import { type ComponentType, useContext, useState } from "react";

import { inputVariants } from "@/components/shared/controlVariants";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { shapeVariants } from "@/components/shared/shape";
import { toneVariants } from "@/components/shared/tone";
import { cn } from "@/lib/utils";
import { type PublishInput, PublishStep } from "../explore/PublishStep";
import { PanelStyleContext } from "./panelStyle";
import TaskAsk, { type AskAnswer } from "./TaskAsk";
import TaskCheckbox from "./TaskCheckbox";
import TaskFacts from "./TaskFacts";
import TaskIcon from "./TaskIcon";
import TaskMore from "./TaskMore";
import TaskNow from "./TaskNow";
import TaskRecord from "./TaskRecord";
import TaskSubtasks from "./TaskSubtasks";
import { isRepeating, type Task } from "./taskModel";
import WatchTrouble from "./WatchTrouble";

interface TaskPanelProps {
  task: Task;
  /** The task this one is a subtask of (parent_id). */
  parent?: Task;
  /** The tasks under this one (their parent_id is this task). */
  childTasks: Task[];
  /** The tasks this one refers to. */
  related?: Task[];
  onChange: (task: Task) => void;
  onAnswer: (task: Task, answer: AskAnswer) => void;
  onDelete: (task: Task) => void;
  onOpen: (task: Task) => void;
  /** Completes a subtask GAIA owns, from its checkbox. */
  onToggleDone: (task: Task) => void;
  /** Turns GAIA's offer on a to-do into a subtask GAIA owns. */
  onAcceptOffer: (task: Task, title: string) => void;
  /** Whether a copy of this task is on Explore as a template. */
  isPublished?: boolean;
  onPublish?: (input: PublishInput) => void;
  onUnpublish?: () => void;
}

interface MenuAction {
  key: string;
  label: string;
  Icon: ComponentType<{ className?: string }>;
  isDanger?: boolean;
  onPress?: () => void;
}

/** The "..." menu: Stop for a one-off GAIA task, Disable for a repeating one, Delete for all. */
function taskMenu(
  task: Task,
  update: (patch: Partial<Task>) => void,
  resume: () => void,
  remove: () => void,
  publish: MenuAction,
): MenuAction[] {
  const isGaia = task.assignee === "gaia";
  const isOff = task.state === "paused";
  const repeats = isRepeating(task.when);
  const stop = () => update({ state: "paused" });
  const actions: MenuAction[] = [];
  // Stopping leaves the task where it is; GAIA just stops working on it (active=false).
  if (isGaia && !repeats && task.state !== "done") {
    actions.push(
      isOff
        ? { key: "resume", label: "Resume", Icon: PlayIcon, onPress: resume }
        : { key: "stop", label: "Stop", Icon: StopCircleIcon, onPress: stop },
    );
  }
  if (repeats && !task.pauseReason) {
    actions.push(
      isOff
        ? { key: "enable", label: "Enable", Icon: PlayIcon, onPress: resume }
        : { key: "disable", label: "Disable", Icon: PauseIcon, onPress: stop },
      publish,
    );
  }
  actions.push({
    key: "delete",
    label: "Delete",
    Icon: Delete02Icon,
    isDanger: true,
    onPress: remove,
  });
  return actions;
}

/**
 * Every task in the sidebar, the same way: its name, what it is, when, and the
 * rest. Yours leads with a checkbox; GAIA's leads with its icon and keeps a record.
 */
export default function TaskPanel({
  task,
  parent,
  childTasks,
  related = [],
  onChange,
  onAnswer,
  onDelete,
  onOpen,
  onToggleDone,
  onAcceptOffer,
  isPublished = false,
  onPublish,
  onUnpublish,
}: TaskPanelProps) {
  const [isPublishing, setIsPublishing] = useState(false);
  const { note } = useContext(PanelStyleContext);
  const isYours = task.assignee === "you";
  const isDone = task.state === "done";
  const isOff = task.state === "paused";
  // Switched off by you (active=false, no pause_reason), not paused by the system.
  const isSwitchedOff = isOff && !task.pauseReason;
  const repeats = isRepeating(task.when);
  const update = (patch: Partial<Task>) => onChange({ ...task, ...patch });
  // A watch's fix can open the When editor from outside its row.
  const [isWhenOpen, setIsWhenOpen] = useState(false);

  const title = (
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
            "field-sizing-content block w-full min-w-0 flex-1 resize-none text-xl leading-7 font-medium",
            isDone && "line-through decoration-zinc-600",
          ),
        }),
      })}
    />
  );

  const resume = () => update({ state: repeats ? "standing" : "running" });
  const publish: MenuAction = isPublished
    ? {
        key: "unpublish",
        label: "Unpublish",
        Icon: Share01Icon,
        onPress: onUnpublish,
      }
    : {
        key: "publish",
        label: "Publish to Explore",
        Icon: Share01Icon,
        onPress: () => setIsPublishing(true),
      };
  const menu = taskMenu(task, update, resume, () => onDelete(task), publish);

  const runNow = () =>
    update({
      runs: [
        {
          id: crypto.randomUUID(),
          at: "Just now",
          outcome: "success",
          summary: "Started by you",
          duration: "1s",
          trigger: "manual",
          trace: [],
        },
        ...task.runs,
      ],
    });

  const record = isYours ? null : <TaskRecord task={task} />;
  return (
    <div className="group/panel flex h-full flex-col">
      <div className="min-h-0 flex-1 space-y-4 overflow-y-auto px-6 pt-2 pb-6 wrap-anywhere">
        <div className="space-y-1.5">
          {isYours ? (
            <div className="flex items-start gap-3">
              <span className="flex h-7 shrink-0 items-center">
                <TaskCheckbox
                  label={isDone ? "Reopen" : "Mark done"}
                  isSelected={isDone}
                  priority={task.priority}
                  onChange={(done) =>
                    update({ state: done ? "done" : "open", doneToday: done })
                  }
                />
              </span>
              {title}
            </div>
          ) : (
            <div className={task.icon ? "space-y-3" : "space-y-1"}>
              <TaskIcon
                icon={task.icon}
                onChange={(icon) => update({ icon })}
              />
              {title}
            </div>
          )}
          {/* One body under the name: your notes on a to-do, the brief on GAIA's task. */}
          {!task.isReminder && (
            <TextArea
              aria-label={isYours ? "Description" : "What GAIA should do"}
              dir="auto"
              value={(isYours ? task.description : task.instructions) ?? ""}
              onChange={(event) =>
                update(
                  isYours
                    ? { description: event.target.value }
                    : { instructions: event.target.value },
                )
              }
              placeholder={isYours ? "Add a note" : "Add details for GAIA"}
              rows={1}
              className={inputVariants({
                variant: "inline",
                placeholder: "subtle",
                className: toneVariants({
                  tone: "faint",
                  className: cn(
                    "field-sizing-content block w-full resize-none text-sm leading-relaxed",
                    isYours && note === "title" && "ml-8 w-[calc(100%-2rem)]",
                  ),
                }),
              })}
            />
          )}
        </div>

        {isSwitchedOff && (
          <div className="flex items-center justify-between gap-3 rounded-xl bg-white/[0.05] py-1.5 pr-1.5 pl-3">
            <p className="text-sm text-zinc-300">
              {repeats ? "Disabled" : "Stopped"}
            </p>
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
          <TaskAsk task={task} onAnswer={(answer) => onAnswer(task, answer)} />
        )}

        <WatchTrouble
          task={task}
          update={update}
          onChangeWatch={() => setIsWhenOpen(true)}
        />

        {isPublishing && onPublish && !isPublished && (
          <PublishStep
            task={task}
            onPublish={(input) => {
              onPublish(input);
              setIsPublishing(false);
            }}
            onCancel={() => setIsPublishing(false)}
          />
        )}

        <div>
          <TaskNow task={task} />

          <TaskFacts
            task={task}
            update={update}
            parent={parent}
            onOpen={onOpen}
            isWhenOpen={isWhenOpen}
            onWhenOpenChange={setIsWhenOpen}
          />

          <TaskMore
            task={task}
            update={update}
            related={related}
            onOpen={onOpen}
          />
        </div>

        <div className="space-y-3 border-t border-white/[0.06] pt-3 empty:hidden">
          {!task.isReminder && (
            <TaskSubtasks
              task={task}
              update={update}
              childTasks={childTasks}
              onOpen={onOpen}
              onToggleDone={onToggleDone}
              onAcceptOffer={(title) => onAcceptOffer(task, title)}
            />
          )}

          {record}
        </div>
      </div>

      <div className="flex items-center gap-2 p-3">
        {!isYours && repeats && !isOff && (
          <GaiaButton
            size="sm"
            variant="default-soft"
            onPress={runNow}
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
