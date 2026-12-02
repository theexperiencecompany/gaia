"use client";

import { useSearchParams } from "next/navigation";
import { Suspense } from "react";
import { DEMO_TASKS } from "./demoTasks";
import TasksBoard from "./TasksBoard";
import TasksMovedBanner from "./TasksMovedBanner";

/** ?state=empty shows the page as a brand-new user first sees it. */
export default function TasksDemoPage() {
  return (
    <Suspense>
      <TasksDemo />
    </Suspense>
  );
}

function TasksDemo() {
  const isFirstRun = useSearchParams().get("state") === "empty";
  return (
    <TasksBoard
      initialTasks={isFirstRun ? [] : DEMO_TASKS}
      belowHeading={<TasksMovedBanner />}
    />
  );
}
