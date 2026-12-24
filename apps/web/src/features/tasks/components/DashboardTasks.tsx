"use client";

import {
  Alert01Icon,
  BubbleChatAddIcon,
  ChartLineData01Icon,
  CheckmarkCircle02Icon,
  FlashIcon,
  Flowchart01Icon,
  InformationCircleIcon,
  MagicWand01Icon,
  TaskDailyIcon,
  ZapIcon,
} from "@icons";
import { useMemo } from "react";

import BaseCardView, {
  type CardAction,
} from "@/features/chat/components/interface/BaseCardView";
import { TaskRows } from "@/features/tasks/components/TaskRows";
import { TASKS_PATH } from "@/features/tasks/constants";
import { useTaskActions, useTasks } from "@/features/tasks/hooks/useTasks";
import type { Assignee, Task } from "@/features/tasks/model/taskModel.types";
import { DEFAULT_VIEW, sorted } from "@/features/tasks/model/viewModel";
import { useRouter } from "@/i18n/navigation";
import { useAppendToInput } from "@/stores/composerStore";

/** Rows a card shows; the page has the rest. */
const SHOWN = 5;
const ICON = "size-4 text-ink-muted";

type Prompt = Pick<CardAction, "key" | "label" | "description" | "icon"> & {
  prompt: string;
};

/** What each card offers to ask GAIA about its tasks. */
const PROMPTS: Record<Assignee, Prompt[]> = {
  you: [
    {
      key: "plan-day",
      icon: <TaskDailyIcon className={ICON} />,
      label: "Plan my day",
      description: "Get a time-blocked schedule from tasks and calendar",
      prompt:
        "Look at my tasks, their due dates, and today's calendar events. Give me a time-blocked plan for today: tell me what to work on, in what order, and when.",
    },
    {
      key: "top-three",
      icon: <FlashIcon className={ICON} />,
      label: "What are my top 3 today?",
      description: "Pick the three highest-impact tasks to finish before EOD",
      prompt:
        "Based on my tasks, their priorities, and due dates, tell me the 3 most important things I should finish today and explain why each one matters.",
    },
    {
      key: "slipping",
      icon: <Alert01Icon className={ICON} />,
      label: "Find what's slipping",
      description: "Surface overdue or stale tasks and decide what to do",
      prompt:
        "Look through my tasks and identify everything that's overdue or hasn't been touched in over a week. For each one, suggest whether I should complete it, reschedule it, delegate it, or delete it.",
    },
    {
      key: "break-down",
      icon: <Flowchart01Icon className={ICON} />,
      label: "Break down big tasks",
      description: "Turn complex tasks into ordered checklists",
      prompt:
        "Look at my tasks and identify any that are too large or vague to action directly. For each one, break it down into a clear, ordered checklist I can actually complete.",
    },
    {
      key: "capture",
      icon: <BubbleChatAddIcon className={ICON} />,
      label: "Capture action items",
      description: "Scan recent emails and chats for commitments",
      prompt:
        "Scan my recent emails and GAIA conversations for any commitments, promises, or action items I've made that aren't already captured as tasks. Create tasks for anything you find.",
    },
    {
      key: "weekly-review",
      icon: <ChartLineData01Icon className={ICON} />,
      label: "Weekly review",
      description: "What got done, what slipped, and what to focus on next",
      prompt:
        "Run a weekly review for me. Summarise what tasks I completed this week, what slipped, and recommend the top priorities I should focus on next week.",
    },
  ],
  gaia: [
    {
      key: "suggest",
      icon: <MagicWand01Icon className={ICON} />,
      label: "Suggest new ones",
      description: "Find things in my email and calendar GAIA could take over",
      prompt:
        "Based on my email, calendar, and task patterns, suggest 5 high-impact tasks you could take over for me. For each one, explain what it would automate and how much time it would save me.",
    },
    {
      key: "health",
      icon: <Alert01Icon className={ICON} />,
      label: "Check their health",
      description: "Flag what hasn't run in a while or keeps failing",
      prompt:
        "Review the tasks you run for me and check their recent activity. Identify any that haven't run in a while, seem broken, or may need updating. Give me a health report.",
    },
    {
      key: "explain",
      icon: <InformationCircleIcon className={ICON} />,
      label: "Explain them",
      description: "A plain-English summary of what each one does",
      prompt:
        "Give me a plain-English summary of each task you run for me: what starts it, what it does, and what problem it solves.",
    },
    {
      key: "optimise",
      icon: <ZapIcon className={ICON} />,
      label: "Improve one",
      description: "Review the most complex one and suggest improvements",
      prompt:
        "Pick the task you run for me that seems most complex or runs most often and suggest specific improvements to its instructions or timing to make it more reliable or efficient.",
    },
  ],
};

const CARDS: Record<
  Assignee,
  { title: string; empty: string; icon: React.ReactNode }
> = {
  you: {
    title: "On your plate",
    empty: "Nothing on your plate",
    icon: <CheckmarkCircle02Icon className="size-6 text-ink-faint" />,
  },
  gaia: {
    title: "On GAIA's plate",
    empty: "Nothing on GAIA's plate",
    icon: <ZapIcon className="size-6 text-ink-faint" />,
  },
};

const isShown = (task: Task, owner: Assignee) =>
  task.assignee === owner &&
  !task.parentId &&
  task.state !== "done" &&
  task.state !== "paused";

/** One owner's tasks on the dashboard: the few due first, and what to ask GAIA about them. */
export default function DashboardTasks({ owner }: { owner: Assignee }) {
  const router = useRouter();
  const appendToInput = useAppendToInput();
  const { toggleDone } = useTaskActions();
  const { tasks, isPending, isFetching, isError, refetch } = useTasks({
    search: "",
    includeDone: false,
  });
  const shown = sorted(
    tasks.filter((task) => isShown(task, owner)),
    DEFAULT_VIEW.sort,
  ).slice(0, SHOWN);
  const { title, empty, icon } = CARDS[owner];
  const actions = useMemo(
    (): CardAction[] =>
      PROMPTS[owner].map(({ prompt, ...action }) => ({
        ...action,
        onPress: () => appendToInput(prompt),
      })),
    [owner, appendToInput],
  );

  return (
    <BaseCardView
      title={title}
      icon={icon}
      isFetching={isPending || isFetching}
      isEmpty={!isPending && shown.length === 0}
      error={isError && tasks.length === 0 ? "failed" : null}
      emptyMessage={empty}
      errorMessage="Your tasks didn't load"
      onRefresh={() => void refetch()}
      path={TASKS_PATH}
      actions={actions}
    >
      <div className="p-2">
        <TaskRows
          tasks={shown}
          onToggleDone={(task) => void toggleDone(task)}
          onOpen={(task) => router.push(`${TASKS_PATH}/${task.id}`)}
        />
      </div>
    </BaseCardView>
  );
}
