"use client";

import { PlusSignIcon } from "@icons";
import type { TaskCreateRequest } from "@shared/api/generated";
import { useEffect, useState } from "react";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { FirstStepsCard } from "@/features/first-steps";
import { HomeAsks } from "@/features/home/components/HomeAsks";
import { HomeBrief } from "@/features/home/components/HomeBrief";
import { HomeDay } from "@/features/home/components/HomeDay";
import { HomeGreeting } from "@/features/home/components/HomeGreeting";
import { HomeSection } from "@/features/home/components/HomeSection";
import { useToday } from "@/features/home/hooks/useToday";
import { tasksApi } from "@/features/tasks/api/tasksApi";
import NewTaskModal from "@/features/tasks/components/NewTaskModal";
import { TaskRows } from "@/features/tasks/components/TaskRows";
import { UndoBar } from "@/features/tasks/components/UndoBar";
import { taskPath } from "@/features/tasks/constants";
import { useTaskActions, useTasks } from "@/features/tasks/hooks/useTasks";
import { groupsOf, isAsking } from "@/features/tasks/model/askModel";
import { isListed, isYours } from "@/features/tasks/model/taskModel";
import type { Task } from "@/features/tasks/model/taskModel.types";
import { sorted } from "@/features/tasks/model/viewModel";
import { useHeader } from "@/hooks/layout/useHeader";
import { useRouter } from "@/i18n/navigation";

/** The day on the left; the brief and everything there is to do on the right. */
export function Home() {
  const router = useRouter();
  const { setHeader } = useHeader();
  const { events, minute } = useToday();
  const { tasks, isPending } = useTasks({ search: "", includeDone: false });
  const { toggleDone, keep } = useTaskActions();
  const [isNew, setIsNew] = useState(false);

  useEffect(() => {
    setHeader(
      <div className="flex w-full justify-end pr-2">
        <GaiaButton
          size="sm"
          variant="default-soft"
          tone="ink"
          onPress={() => setIsNew(true)}
          data-keyboard-shortcut="create-task"
          className="text-sm"
        >
          <PlusSignIcon className="size-4" />
          New task
        </GaiaButton>
      </div>,
    );
    return () => setHeader(null);
  }, [setHeader]);

  const open = ({ id }: { id: string }) => router.push(taskPath(id));
  const add = async (request: TaskCreateRequest) => {
    const task = await tasksApi.create(request);
    keep(task);
    open(task);
  };
  const tick = (task: Task) => void toggleDone(task);

  const asks = groupsOf(tasks.filter(isAsking)).flatMap(({ items }) => items);
  const rest = sorted(
    tasks.filter((task) => !isAsking(task) && isListed(task)),
    "due",
  );
  const isOpen = (task: Task) =>
    task.state !== "done" && task.state !== "paused";
  const lists = [
    {
      title: "Your to-dos",
      tasks: rest.filter((task) => isYours(task) && isOpen(task)),
    },
    {
      title: "What GAIA is doing",
      tasks: rest.filter((task) => !isYours(task) && isOpen(task)),
    },
    {
      title: "Done today",
      tasks: rest.filter((task) => task.isDoneToday),
      // With nothing left for you, what got done is the news.
      startsOpen: asks.length === 0,
    },
  ].filter((list) => list.tasks.length > 0);

  return (
    <main className="grid h-full grid-cols-1 gap-x-10 overflow-y-auto px-6 text-ink lg:grid-cols-[minmax(0,2fr)_minmax(0,3fr)] lg:overflow-hidden xl:gap-x-14">
      <div className="flex flex-col gap-6 pt-6 lg:min-h-0">
        <HomeGreeting
          asks={asks}
          meetingsLeft={events?.filter((event) => event.from > minute).length}
          isReady={!isPending}
        />
        <div inert={!events} className={events ? undefined : "opacity-40"}>
          <HomeDay events={events ?? []} minute={minute} />
        </div>
      </div>
      <div className="no-scrollbar pt-6 pb-24 lg:min-h-0 lg:overflow-y-auto">
        <div className="@container space-y-8">
          <HomeBrief />
          <FirstStepsCard />
          <HomeAsks asks={asks} onOpenPage={open} />
          {lists.map((list) => (
            <HomeSection
              key={list.title}
              title={list.title}
              count={list.tasks.length}
              startsOpen={list.startsOpen}
            >
              <TaskRows tasks={list.tasks} onToggleDone={tick} onOpen={open} />
            </HomeSection>
          ))}
        </div>
        <div className="pointer-events-none sticky bottom-0">
          <UndoBar />
        </div>
      </div>
      {isNew && <NewTaskModal onClose={() => setIsNew(false)} onCreate={add} />}
    </main>
  );
}
