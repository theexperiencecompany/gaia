"use client";

import { Skeleton } from "@heroui/react";
import type { TaskCreateRequest } from "@shared/api/generated";
import { useDeferredValue, useEffect, useState } from "react";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { tasksApi } from "@/features/tasks/api/tasksApi";
import type { AskPlace } from "@/features/tasks/components/asks/AskFrame";
import { AskList } from "@/features/tasks/components/asks/AskList";
import { AskPage } from "@/features/tasks/components/asks/AskPage";
import { QuickRepliesPage } from "@/features/tasks/components/asks/QuickRepliesPage";
import { BoardHeader } from "@/features/tasks/components/BoardHeader";
import { GoingOut } from "@/features/tasks/components/inbox/GoingOut";
import { ReplyOffer } from "@/features/tasks/components/inbox/ReplyOffer";
import { NewTodoRow } from "@/features/tasks/components/NewTask";
import NewTaskModal from "@/features/tasks/components/NewTaskModal";
import OwnerSection from "@/features/tasks/components/OwnerSection";
import { TaskPage } from "@/features/tasks/components/page/TaskPage";
import TasksMovedBanner from "@/features/tasks/components/TasksMovedBanner";
import { UndoBar } from "@/features/tasks/components/UndoBar";
import { TASKS_PATH } from "@/features/tasks/constants";
import {
  useTask,
  useTaskActions,
  useTasks,
} from "@/features/tasks/hooks/useTasks";
import {
  groupsOf,
  isAsking,
  isQuickReplies,
  QUICK_REPLIES_ID,
} from "@/features/tasks/model/askModel";
import type { AskItem } from "@/features/tasks/model/askModel.types";
import { isListed, isYours } from "@/features/tasks/model/taskModel";
import type { Assignee, Task } from "@/features/tasks/model/taskModel.types";
import {
  appsIn,
  DEFAULT_VIEW,
  listed,
  matchesView,
  type TaskView,
} from "@/features/tasks/model/viewModel";
import { toast } from "@/lib/toast";
import { cn } from "@/lib/utils";

/** Keeps the open task in the address, so a reload or a shared link opens it again. */
function showInAddress(taskId: string | null) {
  const { pathname } = window.location;
  const root = pathname.slice(
    0,
    pathname.indexOf(TASKS_PATH) + TASKS_PATH.length,
  );
  window.history.replaceState(null, "", taskId ? `${root}/${taskId}` : root);
}

/** The task open on its page, which may be one the list doesn't hold. */
function OpenedTask({
  id,
  row,
  place,
  onOpen,
  onClose,
}: {
  id: string;
  row?: Task;
  place: AskPlace;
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
    <TaskPage saved={task} place={place} onOpen={onOpen} onClose={onClose} />
  );
}

/** Whether a task is this one, or one of the short replies this one holds. */
const isIn = (item: AskItem, taskId: string) =>
  item.id === taskId ||
  (isQuickReplies(item) && item.replies.some(({ id }) => id === taskId));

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

/** The Tasks page: sections of rows, and the page a row opens. */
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
  const askGroups = groupsOf(shown.filter(isAsking));
  const goingOut = tasks.flatMap(({ id, goingOut: reply }) =>
    reply ? [<GoingOut key={id} taskId={id} reply={reply} />] : [],
  );
  const needsYou = askGroups.flatMap((group) => group.items);
  const topLevel = shown.filter(isListed);
  const mine = topLevel.filter((task) => isYours(task) && !isAsking(task));
  const gaias = topLevel.filter((task) => !isYours(task) && !isAsking(task));
  /** The rows of the section the open one is in, from top to bottom. */
  const around = [mine, gaias]
    .map((tasks) => {
      const { dated, undated, repeating } = listed(tasks, view);
      return [...dated, ...undated, ...repeating];
    })
    .find((rows) => rows.some((task) => task.id === openId));
  const asked = needsYou.find((item) => openId && isIn(item, openId));
  /** Where the open one stands among those listed with it, and the way to its neighbours. */
  const placeAmong = (items: { id: string }[], id?: string): AskPlace => {
    const at = items.findIndex((item) => item.id === id);
    const to = (item?: { id: string }) => item && (() => open(item));
    return {
      at: at + 1,
      of: at < 0 ? 0 : items.length,
      onBack: to(items[at - 1]),
      onNext: at < 0 ? undefined : to(items[at + 1]),
    };
  };
  const place = placeAmong(needsYou, asked?.id);
  const isOpen = openId !== null && openId !== QUICK_REPLIES_ID;
  const isTaskOpen = isOpen && !asked && !isPending;
  const isPageOpen = isTaskOpen || asked !== undefined;

  return (
    <>
      {asked &&
        (isQuickReplies(asked) ? (
          <QuickRepliesPage item={asked} place={place} onClose={close} />
        ) : (
          <AskPage
            key={asked.id}
            task={asked}
            place={place}
            onClose={close}
            onOpen={open}
          />
        ))}
      {/* Kept mounted under a task's page, so going back finds the list where it was. */}
      <main
        className={cn(
          "h-full w-full overflow-y-auto text-ink",
          isPageOpen && "hidden",
        )}
      >
        <div className="mx-auto w-full max-w-4xl space-y-11 px-5 pb-32 pt-6">
          <h1 className="sr-only">Tasks</h1>
          <TasksMovedBanner tasks={tasks} />
          <section className="space-y-4">
            <BoardHeader
              waiting={needsYou.length}
              isSettled={!isPending && !isError && view === DEFAULT_VIEW}
              view={view}
              apps={appsIn(tasks)}
              onView={setView}
              onNew={() => compose()}
              onStart={() => open(needsYou[0])}
            />
            {needsYou.length > 0 && (
              <AskList groups={askGroups} onOpenPage={open} />
            )}
          </section>

          {isPending && <LoadingRows />}

          {isError && tasks.length === 0 && (
            <div className="flex items-center gap-3 px-2">
              <p className="text-sm leading-5 text-ink-faint">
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

          {goingOut.length > 0 && <ul className="space-y-2">{goingOut}</ul>}

          <ReplyOffer />

          {search && !isPending && needsYou.length + topLevel.length === 0 && (
            <p className="px-2 text-sm leading-5 text-ink-faint">
              No task mentions "{search}".
            </p>
          )}

          {!isPending && !(isError && tasks.length === 0) && (
            <>
              {view.owner !== "gaia" && (
                <OwnerSection
                  id="mine"
                  category="todos"
                  view={view}
                  title="Your to-dos"
                  repeatingTitle="Repeating tasks"
                  emptyLine="Nothing to do."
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
                  category="gaia"
                  view={view}
                  title="What GAIA is doing"
                  repeatingTitle="Repeating"
                  emptyLine="Nothing yet. Hand it anything."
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
                  className="text-sm"
                >
                  Show older finished tasks
                </GaiaButton>
              )}
            </>
          )}
        </div>
        {!isPageOpen && (
          <div className="pointer-events-none sticky bottom-6 -mt-16">
            <UndoBar />
          </div>
        )}
      </main>

      {composing && (
        <NewTaskModal
          initialAssignee={composing.assignee}
          onClose={() => setComposing(null)}
          onCreate={add}
        />
      )}

      {/* An ask opens on its page, which waits for the list to say it is one. */}
      {isTaskOpen && (
        <OpenedTask
          key={openId}
          id={openId}
          row={tasks.find((task) => task.id === openId)}
          place={placeAmong(around ?? [], openId)}
          onOpen={open}
          onClose={close}
        />
      )}
    </>
  );
}
