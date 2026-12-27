"use client";

import { colorOf, StateMark } from "@/features/tasks/components/TaskGlyph";
import TaskIconPicker from "@/features/tasks/components/TaskIconPicker";
import { glyphLabel } from "@/features/tasks/model/statusModel";
import type { Task } from "@/features/tasks/model/taskModel.types";

/** A GAIA task's icon, pressed to choose one. Until then it is the mark its row has in the list. */
export default function TaskIcon({
  task,
  onChange,
}: {
  task: Task;
  onChange: (icon: Task["icon"]) => void;
}) {
  return (
    <div
      title={
        task.icon?.name
          ? "Change icon"
          : `${glyphLabel(task)}. Press to choose an icon.`
      }
      className="w-fit"
    >
      <TaskIconPicker
        icon={task.icon}
        onChange={onChange}
        emptyIcon={<StateMark task={task} />}
        emptyColor={colorOf(task)}
      />
    </div>
  );
}
