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
import { TodoRow } from "./TodoRow";

const CARD =
  "mt-3 w-fit rounded-2xl rounded-bl-none bg-zinc-800 p-4 min-w-[400px]";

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
    <Box className="rounded-xl bg-zinc-900 p-3 text-center">
      <Paragraph className={`text-xl font-semibold ${color}`}>
        {value}
      </Paragraph>
      <Paragraph className="text-xs text-zinc-500">{label}</Paragraph>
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
    { label: "Total", value: stats.total, color: "text-zinc-100" },
    { label: "Done", value: stats.completed, color: "text-green-500" },
    { label: "Pending", value: stats.pending, color: "text-yellow-500" },
  ];
  const whenAny = [
    { label: "Overdue", value: stats.overdue, color: "text-red-500" },
    { label: "Today", value: counts?.today, color: "text-blue-500" },
    { label: "Soon", value: counts?.upcoming, color: "text-purple-500" },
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
            className="flex w-full cursor-pointer items-center justify-between gap-3 rounded-xl bg-zinc-900 p-3 text-left hover:bg-zinc-900/70"
            onPress={() => openPath(`/todos/project/${project.id}`)}
          >
            <Box className="flex items-center gap-3">
              {project.color && (
                <Box
                  className="h-3 w-3 rounded-full"
                  style={{ backgroundColor: project.color }}
                />
              )}
              <Text className="text-sm font-medium text-zinc-100">
                {project.name}
              </Text>
            </Box>
            <Box className="flex items-center gap-2 text-xs text-zinc-500">
              {project.todo_count !== undefined && (
                <Text>{project.todo_count} tasks</Text>
              )}
              {completion?.[project.id] !== undefined && (
                <>
                  <Box className="h-1 w-1 rounded-full bg-zinc-500" />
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
    <ScrollShadow className="mt-3 flex max-h-[400px] w-full max-w-xl flex-col gap-2">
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
          className="rounded-2xl bg-zinc-800 hover:bg-zinc-800/80"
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
      <Box className="mt-3 w-fit min-w-[300px] rounded-2xl rounded-bl-none bg-zinc-800 p-6 text-center">
        <CheckmarkCircle02Icon className="mx-auto h-8 w-8 text-zinc-600" />
        <Paragraph className="mt-2 text-sm text-zinc-300">
          No tasks found
        </Paragraph>
        {message && (
          <Paragraph className="mt-1 text-xs text-zinc-500">
            {message}
          </Paragraph>
        )}
      </Box>
    );
  if (message && !todos && !stats && !projects)
    return (
      <Box className="mt-3 w-fit rounded-2xl rounded-bl-none bg-zinc-800 p-4">
        <Box className="flex items-center gap-2">
          <CheckmarkCircle02Icon
            className={`h-4 w-4 ${action === "delete" ? "text-red-500" : "text-green-500"}`}
          />
          <Paragraph className="text-sm">{message}</Paragraph>
        </Box>
      </Box>
    );
  return null;
}
