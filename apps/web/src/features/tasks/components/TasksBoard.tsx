"use client";

import { Skeleton } from "@heroui/react";
import { PlusSignIcon } from "@icons";
import type { TaskCreateRequest } from "@shared/api/generated";
import { useDeferredValue, useEffect, useState } from "react";

import RightSidebarPanel from "@/components/layout/sidebar/RightSidebarPanel";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { LinkButton } from "@/components/shared/LinkButton";
import { tasksApi } from "@/features/tasks/api/tasksApi";
import { AskList } from "@/features/tasks/components/asks/AskList";
import { AskPage } from "@/features/tasks/components/asks/AskPage";
import { QuickRepliesPage } from "@/features/tasks/components/asks/QuickRepliesPage";
import { GoingOut } from "@/features/tasks/components/inbox/GoingOut";
import { ReplyOffer } from "@/features/tasks/components/inbox/ReplyOffer";
import { NewTodoRow } from "@/features/tasks/components/NewTask";
import NewTaskModal from "@/features/tasks/components/NewTaskModal";
import OwnerSection from "@/features/tasks/components/OwnerSection";
import { PanelFocus } from "@/features/tasks/components/PanelFocus";
import { SectionHeading } from "@/features/tasks/components/SectionHeading";
import { SelectedTask } from "@/features/tasks/components/selectedTask";
import TaskPanel from "@/features/tasks/components/TaskPanel";
import TasksMovedBanner from "@/features/tasks/components/TasksMovedBanner";
import ViewMenu from "@/features/tasks/components/ViewMenu";
import { EXPLORE_PATH, TASKS_PATH } from "@/features/tasks/constants";
import {
  useTask,
  useTaskActions,
  useTasks,
} from "@/features/tasks/hooks/useTasks";
import { isFixedInSettings } from "@/features/tasks/model/askButtons";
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
  /** The open task shows its settings, though something on it waits for you. */
  const [isDetails, setIsDetails] = useState(false);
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
    setIsDetails(false);
    showInAddress(task.id);
  };
  const openAsk = (item: AskItem) => {
    open(item);
    setIsDetails(!isQuickReplies(item) && isFixedInSettings(item));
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
  const at = isDetails ? -1 : needsYou.findIndex((item) => item.id === openId);
  const asked = needsYou[at];
  const onStepTo = (item?: AskItem) => item && (() => open(item));
  const place = {
    at: at + 1,
    of: needsYou.length,
    onBack: onStepTo(needsYou[at - 1]),
    onNext: onStepTo(needsYou[at + 1]),
  };

  return (
    <SelectedTask.Provider value={openId ?? undefined}>
      {asked &&
        (isQuickReplies(asked) ? (
          <QuickRepliesPage item={asked} place={place} onClose={close} />
        ) : (
          <AskPage
            key={asked.id}
            task={asked}
            place={place}
            onClose={close}
            onDetails={() => setIsDetails(true)}
          />
        ))}
      {/* Kept mounted under an ask's page, so going back finds the list where it was. */}
      <main
        className={cn(
          "h-full w-full overflow-y-auto text-ink",
          asked && "hidden",
        )}
      >
        <div className="mx-auto w-full max-w-[46rem] space-y-11 px-5 pb-32 pt-16">
          <h1 className="sr-only">Tasks</h1>
          <TasksMovedBanner tasks={tasks} />
          <div className="flex items-center justify-between gap-3 px-2">
            {needsYou.length > 0 && (
              <SectionHeading
                id="needs-you"
                title="Needs you"
                count={needsYou.length}
              />
            )}
            <div className="ml-auto flex items-center gap-1">
              <span className="max-sm:hidden">
                <ViewMenu view={view} apps={appsIn(tasks)} onChange={setView} />
              </span>
              <LinkButton
                href={EXPLORE_PATH}
                size="sm"
                variant="quiet"
                tone="muted"
                hoverTone="ink"
                className="text-sm max-sm:hidden"
              >
                Explore
              </LinkButton>
              <GaiaButton
                size="sm"
                variant="default-soft"
                tone="ink"
                onPress={() => compose()}
                data-keyboard-shortcut="create-task"
                className="text-sm"
              >
                <PlusSignIcon className="size-4" />
                <span className="max-sm:sr-only">New task</span>
              </GaiaButton>
              {needsYou.length > 1 && (
                <GaiaButton
                  size="sm"
                  variant="primary"
                  onPress={() => open(needsYou[0])}
                  className="ml-1 text-sm"
                >
                  Go one by one
                </GaiaButton>
              )}
            </div>
          </div>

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

          {needsYou.length > 0 && (
            <section aria-labelledby="section-needs-you">
              <AskList groups={askGroups} onOpenPage={openAsk} />
            </section>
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
                  view={view}
                  title="What GAIA is doing"
                  repeatingTitle="Repeating workflows"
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
      </main>

      {composing && (
        <NewTaskModal
          initialAssignee={composing.assignee}
          onClose={() => setComposing(null)}
          onCreate={add}
        />
      )}

      {/* An ask opens on its page, which waits for the list to say it is one. */}
      {openId && openId !== QUICK_REPLIES_ID && !asked && !isPending && (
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
