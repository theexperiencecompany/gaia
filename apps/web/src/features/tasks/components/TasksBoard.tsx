"use client";

import type { TaskCreateRequest } from "@shared/api/generated";
import { useDeferredValue, useState } from "react";

import { tasksApi } from "@/features/tasks/api/tasksApi";
import { AskList } from "@/features/tasks/components/asks/AskList";
import { BoardHeader } from "@/features/tasks/components/BoardHeader";
import { BoardSections } from "@/features/tasks/components/BoardSections";
import { BoardStatus } from "@/features/tasks/components/BoardStatus";
import { FirstDay } from "@/features/tasks/components/FirstDay";
import { TasksGuide } from "@/features/tasks/components/guide/TasksGuide";
import { GoingOut } from "@/features/tasks/components/inbox/GoingOut";
import { ReplyOffer } from "@/features/tasks/components/inbox/ReplyOffer";
import { LetGoTasks } from "@/features/tasks/components/LetGoTasks";
import NewTaskModal from "@/features/tasks/components/NewTaskModal";
import { OldTasks } from "@/features/tasks/components/OldTasks";
import { OpenedPage } from "@/features/tasks/components/OpenedPage";
import { UndoBar } from "@/features/tasks/components/UndoBar";
import { UsageHold } from "@/features/tasks/components/UsageHold";
import { TASKS_PATH } from "@/features/tasks/constants";
import { useGuide } from "@/features/tasks/hooks/useGuide";
import { useIdeas } from "@/features/tasks/hooks/useIdeas";
import { useOpenAsk } from "@/features/tasks/hooks/useOpenAsk";
import { useTaskActions, useTasks } from "@/features/tasks/hooks/useTasks";
import { QUICK_REPLIES_ID } from "@/features/tasks/model/askModel";
import { placeAmong } from "@/features/tasks/model/askPlace";
import { boardOf, rowsAround } from "@/features/tasks/model/boardModel";
import type { Assignee, Task } from "@/features/tasks/model/taskModel.types";
import {
  appsIn,
  DEFAULT_VIEW,
  type TaskView,
} from "@/features/tasks/model/viewModel";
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
    usageBackAt,
    isPending,
    isError,
    refetch,
    hasNextPage,
    isFetchingNextPage,
    fetchNextPage,
    dataUpdatedAt,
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

  const { askGroups, needsYou, mine, gaias, old, letGo } = boardOf(tasks, view);
  const goingOut = tasks.flatMap(({ id, goingOut: reply }) =>
    reply ? [<GoingOut key={id} taskId={id} reply={reply} />] : [],
  );
  const { ask, quick, place } = useOpenAsk(
    openId,
    needsYou,
    dataUpdatedAt,
    open,
  );
  const hasFailed = isError && tasks.length === 0;
  const isSettled = !isPending && !isError && view === DEFAULT_VIEW;
  const guide = useGuide(tasks);
  const ideas = useIdeas(tasks, isSettled && !isTyping);
  const isFirstDay = ideas.length > 0;
  // Two empty sections would only say again that there is nothing.
  const hasSections =
    tasks.length > 0 || (!isPending && !isError && !isFirstDay);
  const isOpen = openId !== null && openId !== QUICK_REPLIES_ID;
  const isAskOpen = (ask ?? quick) !== undefined;
  const isTaskOpen = isOpen && !isAskOpen && !isPending;
  const isPageOpen = isTaskOpen || isAskOpen;

  return (
    <>
      <OpenedPage
        ask={ask}
        quick={quick}
        // An ask opens on its page, which waits for the list to say it is one.
        taskId={isTaskOpen ? openId : undefined}
        tasks={tasks}
        askPlace={place}
        taskPlace={() =>
          placeAmong(rowsAround(openId, [mine, gaias], view), openId, open)
        }
        onOpen={open}
        onClose={close}
      />
      {/* Kept mounted under a task's page, so going back finds the list where it was. */}
      <main
        className={cn(
          "h-full w-full overflow-y-auto text-ink",
          isPageOpen && "hidden",
        )}
      >
        <div className="mx-auto w-full max-w-4xl space-y-11 px-5 pb-32 pt-6">
          <h1 className="sr-only">Tasks</h1>
          {usageBackAt && <UsageHold backAt={usageBackAt} />}
          <section className="space-y-4">
            <BoardHeader
              waiting={needsYou.length}
              isSettled={isSettled && !isFirstDay}
              view={view}
              apps={appsIn(tasks)}
              onView={setView}
              onNew={() => compose()}
              onStart={() => open(needsYou[0])}
              onHow={guide.open}
            />
            {needsYou.length > 0 && (
              <AskList groups={askGroups} onOpenPage={open} />
            )}
          </section>

          <BoardStatus
            isLoading={isPending}
            onRetry={hasFailed ? () => void refetch() : undefined}
            notFound={
              isPending ||
              needsYou.length + mine.length + gaias.length + old.length > 0
                ? undefined
                : search
            }
          />

          {goingOut.length > 0 && <ul className="space-y-2">{goingOut}</ul>}

          <ReplyOffer />

          {isFirstDay && (
            <FirstDay
              ideas={ideas}
              onNew={() => compose()}
              onHow={guide.open}
            />
          )}

          {hasSections && (
            <BoardSections
              view={view}
              mine={mine}
              gaias={gaias}
              isTyping={isTyping}
              onTyping={(isOn) => {
                if (isOn) close();
                setIsTyping(isOn);
              }}
              onAdd={add}
              onNew={() => compose("gaia")}
              onToggleDone={tick}
              onOpen={open}
              older={
                hasNextPage
                  ? {
                      isLoading: isFetchingNextPage,
                      onShow: () => void fetchNextPage(),
                    }
                  : undefined
              }
            />
          )}
          <OldTasks tasks={old} onOpen={open} />
          <LetGoTasks tasks={letGo} onOpen={open} onToggleDone={tick} />
        </div>
        {!isPageOpen && (
          <div className="pointer-events-none sticky bottom-6 -mt-16">
            <UndoBar />
          </div>
        )}
      </main>

      {guide.isOpen && (
        <TasksGuide hadThemBefore={guide.hadThemBefore} onClose={guide.close} />
      )}

      {composing && (
        <NewTaskModal
          initialAssignee={composing.assignee}
          onClose={() => setComposing(null)}
          onCreate={add}
        />
      )}
    </>
  );
}
