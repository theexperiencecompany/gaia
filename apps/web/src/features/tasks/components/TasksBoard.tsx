"use client";

import { Skeleton } from "@heroui/react";
import { PlusSignIcon } from "@icons";
import type { TaskCreateRequest } from "@shared/api/generated";
import { useDeferredValue, useEffect, useState } from "react";

import RightSidebarPanel from "@/components/layout/sidebar/RightSidebarPanel";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { LinkButton } from "@/components/shared/LinkButton";
import { tasksApi } from "@/features/tasks/api/tasksApi";
import { NewTodoRow } from "@/features/tasks/components/NewTask";
import NewTaskModal from "@/features/tasks/components/NewTaskModal";
import OwnerSection from "@/features/tasks/components/OwnerSection";
import { PanelFocus } from "@/features/tasks/components/PanelFocus";
import { SelectedTask } from "@/features/tasks/components/selectedTask";
import TaskPanel from "@/features/tasks/components/TaskPanel";
import { TaskRows } from "@/features/tasks/components/TaskRows";
import TaskSection from "@/features/tasks/components/TaskSection";
import TasksMovedBanner from "@/features/tasks/components/TasksMovedBanner";
import ViewMenu from "@/features/tasks/components/ViewMenu";
import { EXPLORE_PATH, TASKS_PATH } from "@/features/tasks/constants";
import {
  useTask,
  useTaskActions,
  useTasks,
} from "@/features/tasks/hooks/useTasks";
import type { Assignee, Task } from "@/features/tasks/model/taskModel.types";
import {
  appsIn,
  DEFAULT_VIEW,
  matchesView,
  sorted,
  type TaskView,
} from "@/features/tasks/model/viewModel";
import { toast } from "@/lib/toast";

/** Keeps the open task in the address, so a reload or a shared link opens it again. */
function showInAddress(taskId: string | null) {
  const { pathname } = window.location;
  const root = pathname.slice(
    0,
    pathname.indexOf(TASKS_PATH) + TASKS_PATH.length,
  );
  window.history.replaceState(null, "", taskId ? `${root}/${taskId}` : root);
}

/** The task open in the sidebar, which may be one the list doesn't hold. */
function OpenedTask({
  id,
  row,
  onOpen,
  onClose,
}: {
  id: string;
  row?: Task;
  onOpen: (task: { id: string }) => void;
  onClose: () => void;
}) {
  const { task, error } = useTask(id, row);
  const isMissing = error !== null && !task;
  useEffect(() => {
    if (!isMissing) return;
    toast.error("That task doesn't exist any more");
    onClose();
  }, [isMissing, onClose]);
  if (!task) return null;
  return (
    <RightSidebarPanel mode="sidebar" onClose={onClose}>
      <PanelFocus taskId={id}>
        <TaskPanel saved={task} onOpen={onOpen} onDeleted={onClose} />
      </PanelFocus>
    </RightSidebarPanel>
  );
}

const LOADING_ROWS = ["w-1/2", "w-2/3", "w-2/5", "w-3/5", "w-1/3"];

function LoadingRows() {
  return (
    <div role="status" aria-label="Loading your tasks" className="space-y-4">
      {LOADING_ROWS.map((width) => (
        <div key={width} className="flex h-7 items-center gap-3 px-2">
          <Skeleton className="size-5 rounded-full" />
          <Skeleton className={`h-4 rounded-md ${width}`} />
        </div>
      ))}
    </div>
  );
}

/** The Tasks page: sections of rows, and the sidebar a row opens into. */
export default function TasksBoard({
  initialOpenId,
}: {
  /** The task the address names. */
  initialOpenId?: string;
}) {
  const [view, setView] = useState<TaskView>(DEFAULT_VIEW);
  // Typing stays quick; the server is asked once it settles.
  const search = useDeferredValue(view.query.trim());
  const {
    tasks,
    isPending,
    isError,
    refetch,
    hasNextPage,
    isFetchingNextPage,
    fetchNextPage,
  } = useTasks({ search, includeDone: view.showDone });
  const { toggleDone, keep } = useTaskActions();

  const [openId, setOpenId] = useState<string | null>(initialOpenId ?? null);
  /** A to-do typed straight into your list, from that section's plus. */
  const [isTyping, setIsTyping] = useState(false);
  /** The new-task modal; a section's plus fixes who does it, the header's leaves it to the sentence. */
  const [composing, setComposing] = useState<{ assignee?: Assignee } | null>(
    null,
  );

  const open = (task: { id: string }) => {
    setIsTyping(false);
    setComposing(null);
    setOpenId(task.id);
    showInAddress(task.id);
  };
  const close = () => {
    setOpenId(null);
    setIsTyping(false);
    showInAddress(null);
  };
  const compose = (assignee?: Assignee) => {
    setIsTyping(false);
    setComposing({ assignee });
  };
  const add = async (request: TaskCreateRequest) => {
    const task = await tasksApi.create(request);
    keep(task);
    open(task);
  };
  const tick = (task: Task) => void toggleDone(task);

  const shown = tasks.filter((task) => matchesView(task, view));
  const needsYou = sorted(
    shown.filter((task) => task.need),
    view.sort,
  );
  const topLevel = shown.filter((task) => !task.parentId);
  const mine = topLevel.filter((task) => task.assignee === "you");
  const gaias = topLevel.filter(
    (task) => task.assignee === "gaia" && !task.need,
  );

  return (
    <SelectedTask.Provider value={openId ?? undefined}>
      <main className="h-full w-full overflow-y-auto text-zinc-100">
        <div className="mx-auto w-full max-w-[46rem] space-y-11 px-5 pb-32 pt-16">
          <div className="flex items-center justify-between px-2">
            <h1 className="text-xl leading-7 font-medium text-zinc-100">
              Tasks
            </h1>
            <div className="flex items-center gap-1">
              <ViewMenu view={view} apps={appsIn(tasks)} onChange={setView} />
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
                data-keyboard-shortcut="create-task"
                className="text-[13px]"
              >
                <PlusSignIcon className="size-4" />
                New task
              </GaiaButton>
            </div>
          </div>

          <TasksMovedBanner tasks={tasks} />

          {isPending && <LoadingRows />}

          {isError && tasks.length === 0 && (
            <div className="flex items-center gap-3 px-2">
              <p className="text-sm leading-5 text-zinc-500">
                Your tasks didn't load.
              </p>
              <GaiaButton
                size="sm"
                variant="default-soft"
                onPress={() => void refetch()}
              >
                Try again
              </GaiaButton>
            </div>
          )}

          {needsYou.length > 0 && (
            <TaskSection
              id="needs-you"
              title="Needs you"
              count={needsYou.length}
              urgent
            >
              <TaskRows
                tasks={needsYou}
                isNeedFirst
                onToggleDone={tick}
                onOpen={open}
              />
            </TaskSection>
          )}

          {search && !isPending && needsYou.length + topLevel.length === 0 && (
            <p className="px-2 text-sm leading-5 text-zinc-500">
              No task mentions "{search}".
            </p>
          )}

          {!isPending && !(isError && tasks.length === 0) && (
            <>
              {view.owner !== "gaia" && (
                <OwnerSection
                  id="mine"
                  view={view}
                  title="On your plate"
                  repeatingTitle="Repeating tasks"
                  emptyLine="Nothing on your plate."
                  tasks={mine}
                  onToggleDone={tick}
                  onOpen={open}
                  onNew={() => {
                    close();
                    setIsTyping(true);
                  }}
                  draftRow={
                    isTyping && (
                      <NewTodoRow
                        onCreate={(request) => {
                          // The API client says why one isn't added.
                          add(request).catch(() => undefined);
                        }}
                        onDone={() => setIsTyping(false)}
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
                  onToggleDone={tick}
                  onOpen={open}
                  onNew={() => compose("gaia")}
                />
              )}
              {hasNextPage && (
                <GaiaButton
                  size="sm"
                  variant="quiet"
                  tone="muted"
                  isPending={isFetchingNextPage}
                  onPress={() => void fetchNextPage()}
                  className="text-[13px]"
                >
                  Show older finished tasks
                </GaiaButton>
              )}
            </>
          )}
        </div>
      </main>

      {composing && (
        <NewTaskModal
          initialAssignee={composing.assignee}
          onClose={() => setComposing(null)}
          onCreate={add}
        />
      )}

      {openId && (
        <OpenedTask
          key={openId}
          id={openId}
          row={tasks.find((task) => task.id === openId)}
          onOpen={open}
          onClose={close}
        />
      )}
    </SelectedTask.Provider>
  );
}
