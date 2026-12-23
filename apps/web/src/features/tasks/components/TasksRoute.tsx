"use client";

import { useParams } from "next/navigation";

import TasksBoard from "@/features/tasks/components/TasksBoard";

/** The Tasks page for /tasks and /tasks/<id>: another task's link opens it without the server's page. */
export function TasksRoute() {
  const { id } = useParams<{ id?: string }>();
  return <TasksBoard key={id ?? "list"} initialOpenId={id} />;
}
