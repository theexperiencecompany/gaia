"use client";

import { Tooltip } from "@heroui/react";
import { CheckmarkCircle02Icon } from "@icons";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useMemo } from "react";
import { useTodosShellSummary } from "@/components/effect/todos/useTodosShellSummary";
import { todosHeaderSummary } from "@/components/layout/headers/todosHeaderSummary";
import { ChevronRight } from "@/components/shared/icons";
import { NotificationCenter } from "@/features/notification/components/NotificationCenter";
import TodoModal from "@/features/todo/components/TodoModal";
import { usePathname } from "@/i18n/navigation";
import { useTodoStore } from "@/stores/todoStore";

export default function TodosHeader() {
  const pathname = usePathname();
  const searchParams = useSearchParams();

  // Get data from store instead of making duplicate API call
  const todos = useTodoStore((state) => state.todos);
  const projects = useTodoStore((state) => state.projects);
  const loadCounts = useTodoStore((state) => state.loadCounts);
  const counts = useTodoStore((state) => state.counts);

  // Get filter parameters
  const projectId = searchParams.get("project");
  const priority = searchParams.get("priority");
  const effectRoute = searchParams.get("effect") === "1";

  // The Effect list publishes its own title/count; the React list reads the
  // store. One derivation keeps both branches on the same rule.
  const effectSummary = useTodosShellSummary();

  const { pageTitle, taskCount } = useMemo(
    () =>
      todosHeaderSummary({
        pathname,
        projectId,
        priority,
        projects,
        todos,
        counts,
        effectSummary,
        effectRoute,
      }),
    [
      pathname,
      priority,
      projectId,
      projects,
      todos,
      counts,
      effectSummary,
      effectRoute,
    ],
  );

  return (
    <div className="flex w-full items-center justify-between">
      <div className="flex items-center gap-2 pl-0 text-zinc-500">
        <Link href={"/todos"} className="flex items-center gap-2">
          <CheckmarkCircle02Icon width={20} height={20} />
          <span>Todos</span>
        </Link>
        {pageTitle !== "Inbox" && (
          <>
            <ChevronRight width={18} height={17} />
            <span className="text-zinc-300">{pageTitle}</span>
          </>
        )}

        <ChevronRight width={18} height={17} />
        <span className="text-sm text-zinc-400">
          {taskCount} {taskCount === 1 ? "task" : "tasks"}
        </span>
      </div>

      <div className="relative flex items-center">
        <Tooltip content="Create new todo">
          <div className="group/btn [&_svg]:!h-5 [&_svg]:!w-5 [&_svg]:!text-zinc-400 hover:[&_svg]:!text-primary">
            <TodoModal
              mode="add"
              buttonText=""
              buttonClassName="!p-1.5 !m-0 !bg-transparent !min-w-0 hover:!bg-[#00bbff]/20 data-[hover=true]:!bg-[#00bbff]/20 rounded-xl"
              onSuccess={async () => {
                await loadCounts();
              }}
            />
          </div>
        </Tooltip>
        <NotificationCenter />
      </div>
    </div>
  );
}
