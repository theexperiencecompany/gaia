import type { TaskCardData, TaskResponse } from "@gaia/shared/api/generated";
import { formatDate } from "@gaia/shared/utils";
import { useState } from "react";
import { Linking, View } from "react-native";
import { toast } from "sonner-native";
import { api } from "@/lib/api";
import { webUrl } from "@/lib/constants";
import { Text } from "./elements";
import { Press } from "./press";
import { TaskCheckbox } from "./task-checkbox";

const openTask = (id: string) =>
  void Linking.openURL(webUrl(`/tasks/${encodeURIComponent(id)}`));

function whenOf(task: TaskResponse): string | null {
  if (task.due_at) return formatDate(task.due_at, "dayTime");
  return task.is_repeating ? "Repeats" : null;
}

function TaskLine({ task }: { task: TaskResponse }) {
  // The card keeps the tool's own copy, so a tick made here is laid over it.
  const [isDone, setIsDone] = useState(task.completed_at !== null);
  const when = whenOf(task);

  const tick = async (done: boolean) => {
    setIsDone(done);
    try {
      await api.patch(`/tasks/${encodeURIComponent(task.id)}`, {
        is_done: done,
      });
    } catch {
      setIsDone(!done);
      toast.error("Couldn't update this task, please try again");
    }
  };

  return (
    <View className="flex-row items-center gap-3 px-2 py-2">
      {task.assignee === "user" && (
        <TaskCheckbox
          label={task.title}
          completed={isDone}
          priority={task.priority}
          onChange={(done) => void tick(done)}
          size="md"
        />
      )}
      <Press className="min-w-0 flex-1" onPress={() => openTask(task.id)}>
        <Text
          className={
            isDone
              ? "text-sm text-zinc-500 line-through"
              : "text-sm text-zinc-100"
          }
        >
          {task.title}
        </Text>
        {when && <Text className="mt-0.5 text-xs text-zinc-500">{when}</Text>}
      </Press>
    </View>
  );
}

/** The tasks GAIA made, changed or found; pressing one opens it on the web, which has the Tasks page. */
export function TasksCard({ card }: { card: TaskCardData }) {
  if (card.tasks.length === 0) return null;
  return (
    <View className="mt-3 w-full rounded-2xl rounded-bl-none bg-zinc-800 p-2">
      {card.tasks.map((task) => (
        <TaskLine key={task.id} task={task} />
      ))}
    </View>
  );
}
