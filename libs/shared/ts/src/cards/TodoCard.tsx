import { Box, Paragraph, Press, ScrollShadow, Text } from "@card-kit";
import { updateTodo, useOpenPath, useUserTimezone } from "@card-kit/app";
import { CheckmarkCircle02Icon } from "@icons";
import { useState } from "react";
import type {
  ProjectResponse,
  TodoCardData,
  TodoCounts,
  TodoResponse,
  TodoStats,
} from "../api/generated";
import type { TodoUpdate } from "../types";
import { surfaceVariants } from "./surface";
import { TodoRow } from "./TodoRow";

const CARD = surfaceVariants({
  className: "mt-3 w-fit min-w-100 rounded-bl-none",
});

function StatTile({
  value,
  label,
  color,
}: Readonly<{
  value: number;
  label: string;
  color: string;
}>) {
  return (
    <Box
      className={surfaceVariants({
        tone: "inset",
        size: "sm",
        className: "text-center",
      })}
    >
      <Paragraph className={`text-xl font-semibold ${color}`}>
        {value}
      </Paragraph>
      <Paragraph className="text-xs text-ink-faint">{label}</Paragraph>
    </Box>
  );
}

function TodoStatsView({
  stats,
  counts,
}: Readonly<{
  stats: TodoStats;
  counts: TodoCounts | null;
}>) {
  const always = [
    { label: "Total", value: stats.total, color: "text-ink" },
    { label: "Done", value: stats.completed, color: "text-success" },
    { label: "Pending", value: stats.pending, color: "text-warning" },
  ];
  const whenAny = [
    { label: "Overdue", value: stats.overdue, color: "text-danger" },
    { label: "Today", value: counts?.today, color: "text-tag-blue" },
    { label: "Soon", value: counts?.upcoming, color: "text-tag-violet" },
  ].filter(({ value }) => value);
  return (
    <Box className={CARD}>
      <Box className="mb-3 text-sm">Task Overview</Box>
      <Box className="grid grid-cols-3 gap-2">
        {[...always, ...whenAny].map(({ label, value, color }) => (
          <StatTile
            key={label}
            label={label}
            value={value ?? 0}
            color={color}
          />
        ))}
      </Box>
    </Box>
  );
}

function TodoProjectsView({
  projects,
  completion,
}: Readonly<{
  projects: ProjectResponse[];
  completion: TodoCardData["project_completion"];
}>) {
  const openPath = useOpenPath();
  return (
    <Box className={CARD}>
      <Box className="mb-3 text-sm">Your Projects</Box>
      <Box className="space-y-2">
        {projects.map((project) => (
          <Press
            key={project.id}
            className={surfaceVariants({
              tone: "inset",
              size: "sm",
              className:
                "flex w-full cursor-pointer items-center justify-between gap-3 text-left hover:bg-tint",
            })}
            onPress={() => openPath(`/todos/project/${project.id}`)}
          >
            <Box className="flex items-center gap-3">
              {project.color && (
                <Box
                  className="h-3 w-3 rounded-full"
                  style={{ backgroundColor: project.color }}
                />
              )}
              <Text className="text-sm font-medium text-ink">
                {project.name}
              </Text>
            </Box>
            <Box className="flex items-center gap-2 text-xs text-ink-faint">
              {project.todo_count !== undefined && (
                <Text>{project.todo_count} tasks</Text>
              )}
              {completion?.[project.id] !== undefined && (
                <>
                  <Box className="h-1 w-1 rounded-full bg-ink-faint" />
                  <Text>{completion[project.id]}%</Text>
                </>
              )}
            </Box>
          </Press>
        ))}
      </Box>
    </Box>
  );
}

/** The todos a tool returned, each opening on the todos page. */
function TodoList({
  todos,
  projects,
}: Readonly<{
  todos: TodoResponse[];
  projects: ProjectResponse[] | null;
}>) {
  const openPath = useOpenPath();
  const timezone = useUserTimezone();
  // The card keeps the tool's own copy, so a tick made here is laid over it.
  const [edits, setEdits] = useState<Record<string, TodoUpdate>>({});

  const update = async (id: string, updates: TodoUpdate) => {
    const before = edits[id];
    setEdits((prev) => ({ ...prev, [id]: { ...prev[id], ...updates } }));
    try {
      await updateTodo(id, updates);
    } catch (error) {
      console.error("Updating a todo from its card failed:", error);
      setEdits((prev) => ({ ...prev, [id]: before }));
    }
  };

  return (
    <ScrollShadow className="mt-3 flex max-h-100 w-full max-w-xl flex-col gap-2">
      {todos.map((todo) => (
        <TodoRow
          key={todo.id}
          todo={{
            ...todo,
            completed: edits[todo.id]?.completed ?? todo.completed,
          }}
          projects={projects ?? []}
          onUpdate={(id, updates) => void update(id, updates)}
          onClick={({ id }) => openPath(`/todos?todoId=${id}`)}
          timezone={timezone}
          className="rounded-2xl bg-card hover:bg-card-hover"
        />
      ))}
    </ScrollShadow>
  );
}

export function TodoCard({ card }: Readonly<{ card: TodoCardData }>) {
  const { todos, projects, stats, action, message } = card;
  if (action === "stats" && stats)
    return <TodoStatsView stats={stats} counts={card.counts} />;
  if (projects?.length && !todos)
    return (
      <TodoProjectsView
        projects={projects}
        completion={card.project_completion}
      />
    );
  if (todos?.length) return <TodoList todos={todos} projects={projects} />;
  if (action === "list")
    return (
      <Box
        className={surfaceVariants({
          size: "lg",
          className: "mt-3 w-fit min-w-75 rounded-bl-none text-center",
        })}
      >
        <CheckmarkCircle02Icon className="mx-auto h-8 w-8 text-ink-ghost" />
        <Paragraph className="mt-2 text-sm text-ink-body">
          No tasks found
        </Paragraph>
        {message && (
          <Paragraph className="mt-1 text-xs text-ink-faint">
            {message}
          </Paragraph>
        )}
      </Box>
    );
  if (message && !todos && !stats && !projects)
    return (
      <Box
        className={surfaceVariants({ className: "mt-3 w-fit rounded-bl-none" })}
      >
        <Box className="flex items-center gap-2">
          <CheckmarkCircle02Icon
            className={`h-4 w-4 ${action === "delete" ? "text-danger" : "text-success"}`}
          />
          <Paragraph className="text-sm">{message}</Paragraph>
        </Box>
      </Box>
    );
  return null;
}
