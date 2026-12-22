"use client";

import { PlusSignIcon } from "@icons";
import { type ReactNode, useState } from "react";
import RightSidebarPanel from "@/components/layout/sidebar/RightSidebarPanel";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { LinkButton } from "@/components/shared/LinkButton";
import { toast } from "@/lib/toast";
import { EXPLORE_PATH } from "../explore/TemplateRow";
import { demoOffer, isDemoReminder, OFFER_MS } from "./demoOffers";
import { NewTodoRow } from "./NewTask";
import NewTaskModal from "./NewTaskModal";
import { blankTask } from "./newTaskModel";
import { PanelFocus } from "./PanelFocus";
import type { AskAnswer } from "./TaskAsk";
import { TaskChat } from "./TaskChat";
import { OwnerSection, Rows, SelectedTask } from "./TaskList";
import TaskPanel from "./TaskPanel";
import TaskSection from "./TaskSection";
import { type Assignee, needOf, type Task } from "./taskModel";
import ViewMenu from "./ViewMenu";
import {
  appsIn,
  DEFAULT_VIEW,
  matchesView,
  sorted,
  type TaskView,
} from "./viewModel";

/** The run an answer wakes, as its record reads. */
const ANSWERED: {
  [K in AskAnswer["kind"]]: (answer: AskAnswer) => string;
} = {
  approve: () => "Sent it after you approved",
  deny: () => "Left it unsent, as you asked",
  reply: (answer) =>
    answer.kind === "reply" ? `Picked up your reply: ${answer.text}` : "",
};

interface TasksBoardProps {
  initialTasks: Task[];
  /** The task open in the sidebar when the page loads. */
  initialOpenId?: string;
  /** Shown between the heading and the first section. */
  belowHeading?: ReactNode;
}

/** The Tasks page: sections of rows, and the sidebar a row opens into. */
export default function TasksBoard({
  initialTasks,
  initialOpenId,
  belowHeading,
}: TasksBoardProps) {
  const [tasks, setTasks] = useState<Task[]>(initialTasks);
  const [openTask, setOpenTask] = useState<Task | null>(
    () => initialTasks.find((task) => task.id === initialOpenId) ?? null,
  );
  const opened = tasks.find((task) => task.id === openTask?.id);
  // An answer wakes the task, so it runs and the run is recorded.
  const answer = (task: Task, given: AskAnswer) =>
    replace({
      ...task,
      ask: undefined,
      state: "running",
      waitingOn: undefined,
      runs: [
        {
          id: crypto.randomUUID(),
          at: "Just now",
          outcome: "success",
          summary: ANSWERED[given.kind](given),
          duration: "1s",
          trigger: "manual",
          trace: [],
        },
        ...task.runs,
      ],
    });
  const [creating, setCreating] = useState<Assignee | null>(null);
  const [published, setPublished] = useState<string[]>([]);
  const publish = (task: Task) => {
    setPublished((ids) => [...ids, task.id]);
    toast.success("Published to Explore", {
      description: "People can find it and make their own copy.",
    });
  };
  const unpublish = (task: Task) => {
    setPublished((ids) => ids.filter((id) => id !== task.id));
    toast.info("Unpublished", {
      description: "Tasks people already made from it keep working.",
    });
  };
  /** A to-do typed straight into your list, from that section's plus. */
  const startNew = (assignee: Assignee) => {
    setOpenTask(null);
    setComposing(null);
    setCreating(assignee);
  };
  /** The new-task modal; a section's plus fixes who does it, the header's leaves it to the sentence. */
  const [composing, setComposing] = useState<{ assignee?: Assignee } | null>(
    null,
  );
  const compose = (assignee?: Assignee) => {
    setCreating(null);
    setComposing({ assignee });
  };
  /** The task you are talking to GAIA about, and what you said. */
  const [chat, setChat] = useState<{ id: string; messages: string[] } | null>(
    null,
  );
  const chatTask = tasks.find((task) => task.id === chat?.id);
  const ask = (task: Task, text?: string) => {
    setChat((current) => ({
      id: task.id,
      messages: [
        ...(current?.id === task.id ? current.messages : []),
        ...(text ? [text] : []),
      ],
    }));
    setOpenTask(null);
  };
  const open = (task: Task) => {
    setCreating(null);
    setComposing(null);
    setOpenTask(task);
  };
  const add = (task: Task) => {
    setTasks((current) => [task, ...current]);
    if (task.assignee !== "you") return;
    const read: Partial<Task> = isDemoReminder(task)
      ? { isReminder: true }
      : { offer: demoOffer(task.title) };
    setTimeout(
      () =>
        setTasks((current) =>
          current.map((item) =>
            item.id === task.id ? { ...item, ...read } : item,
          ),
        ),
      OFFER_MS,
    );
  };
  const remove = (gone: Task) => {
    setOpenTask(null);
    setTasks((current) =>
      current.filter(
        (task) => task.id !== gone.id && task.parentId !== gone.id,
      ),
    );
  };
  const replace = (next: Task) =>
    setTasks((current) =>
      current.map((task) => (task.id === next.id ? next : task)),
    );

  /** Ticks a task, or the checklist item a step row stands for. */
  const toggleDone = (target: Task) =>
    setTasks((current) =>
      current.map((task) => {
        if (task.id === target.id) {
          return task.state === "done"
            ? { ...task, state: "open", doneToday: false }
            : { ...task, state: "done", doneToday: true };
        }
        if (task.id !== target.parentId) return task;
        return {
          ...task,
          checklist: task.checklist.map((item) =>
            item.id === target.id
              ? { ...item, completed: !item.completed }
              : item,
          ),
        };
      }),
    );

  // GAIA's offer on a to-do becomes a task GAIA owns, filed under the to-do.
  const acceptOffer = (todo: Task, title: string) =>
    setTasks((current) => [
      ...current.map((task) =>
        task.id === todo.id ? { ...task, offer: undefined } : task,
      ),
      {
        ...blankTask("gaia"),
        title,
        parentId: todo.id,
        status: "Getting started",
      },
    ]);

  const [view, setView] = useState<TaskView>(DEFAULT_VIEW);
  const shown = tasks.filter((task) => matchesView(task, view));
  const needsYou = sorted(
    shown.filter((task) => needOf(task)),
    view.sort,
  );
  const topLevel = shown.filter((task) => !task.parentId);
  const mine = topLevel.filter((task) => task.assignee === "you");
  const gaias = topLevel.filter(
    (task) => task.assignee === "gaia" && !needsYou.includes(task),
  );

  return (
    <SelectedTask.Provider value={opened?.id}>
      <div className="dark relative flex h-full w-full bg-primary-bg text-zinc-100 selection:bg-[#00364b] selection:text-accent">
        <main className="min-w-0 flex-1 overflow-y-auto">
          {chat && chatTask ? (
            <TaskChat
              task={chatTask}
              messages={chat.messages}
              onOpen={() => open(chatTask)}
              onBack={() => setChat(null)}
            />
          ) : (
            <div className="mx-auto w-full max-w-[46rem] space-y-11 px-5 pb-32 pt-16">
              <div className="flex items-center justify-between px-2">
                <h1 className="text-xl leading-7 font-medium text-zinc-100">
                  Tasks
                </h1>
                <div className="flex items-center gap-1">
                  <ViewMenu
                    view={view}
                    apps={appsIn(tasks)}
                    onChange={setView}
                  />
                  <LinkButton
                    href={EXPLORE_PATH}
                    size="sm"
                    variant="quiet"
                    tone="muted"
                    hoverTone="bright"
                    className="text-[13px]"
                  >
                    Explore
                  </LinkButton>
                  <GaiaButton
                    size="sm"
                    variant="tertiary"
                    tone="strong"
                    onPress={() => compose()}
                    className="text-[13px]"
                  >
                    <PlusSignIcon className="size-4" />
                    New task
                  </GaiaButton>
                </div>
              </div>

              {belowHeading}

              {needsYou.length > 0 && (
                <TaskSection
                  id="needs-you"
                  title="Needs you"
                  count={needsYou.length}
                  urgent
                >
                  <Rows
                    tasks={needsYou}
                    all={tasks}
                    isNeedFirst
                    onToggleDone={toggleDone}
                    onOpen={open}
                  />
                </TaskSection>
              )}

              {view.query.trim() && needsYou.length + topLevel.length === 0 && (
                <p className="px-2 text-sm leading-5 text-zinc-500">
                  No task named "{view.query.trim()}".
                </p>
              )}

              {tasks.length === 0 && !creating ? (
                <p className="px-2 text-sm leading-5 text-zinc-500">
                  No tasks yet. Add one for yourself, or hand one to GAIA.
                </p>
              ) : (
                <>
                  {view.owner !== "gaia" && (
                    <OwnerSection
                      id="mine"
                      view={view}
                      title="On your plate"
                      repeatingTitle="Repeating tasks"
                      emptyLine="Nothing on your plate."
                      tasks={mine}
                      all={tasks}
                      onToggleDone={toggleDone}
                      onOpen={open}
                      onNew={() => startNew("you")}
                      draftRow={
                        creating === "you" && (
                          <NewTodoRow
                            onCreate={(task) => {
                              add(task);
                              open(task);
                            }}
                            onDone={() => setCreating(null)}
                          />
                        )
                      }
                    />
                  )}
                  {view.owner !== "you" && (
                    <OwnerSection
                      id="gaia"
                      view={view}
                      title="On GAIA's plate"
                      repeatingTitle="Repeating workflows"
                      emptyLine="Nothing on GAIA's plate."
                      tasks={gaias}
                      all={tasks}
                      onToggleDone={toggleDone}
                      onOpen={open}
                      onNew={() => compose("gaia")}
                    />
                  )}
                </>
              )}
            </div>
          )}
        </main>
      </div>

      {composing && (
        <NewTaskModal
          initialAssignee={composing.assignee}
          onClose={() => setComposing(null)}
          onCreate={(task) => {
            add(task);
            open(task);
          }}
        />
      )}

      {opened && (
        <RightSidebarPanel
          mode="sidebar"
          onClose={() => {
            setOpenTask(null);
            setCreating(null);
          }}
        >
          <PanelFocus taskId={opened.id}>
            <TaskPanel
              key={opened.id}
              task={opened}
              parent={tasks.find((task) => task.id === opened.parentId)}
              childTasks={tasks.filter((task) => task.parentId === opened.id)}
              related={tasks.filter((task) =>
                opened.related?.includes(task.id),
              )}
              onChange={replace}
              onAnswer={answer}
              onDelete={remove}
              onOpen={open}
              onToggleDone={toggleDone}
              onAcceptOffer={acceptOffer}
              onAsk={ask}
              isPublished={published.includes(opened.id)}
              onPublish={() => publish(opened)}
              onUnpublish={() => unpublish(opened)}
            />
          </PanelFocus>
        </RightSidebarPanel>
      )}
    </SelectedTask.Provider>
  );
}
