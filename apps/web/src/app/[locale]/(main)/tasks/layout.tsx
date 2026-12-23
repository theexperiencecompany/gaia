import type { ReactNode } from "react";

import { TasksRoute } from "@/features/tasks/components/TasksRoute";

export default function TasksLayout({ children }: { children: ReactNode }) {
  return (
    <>
      <TasksRoute />
      {children}
    </>
  );
}
