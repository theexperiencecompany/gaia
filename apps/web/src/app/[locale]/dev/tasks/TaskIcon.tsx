"use client";

import { useEffect, useRef } from "react";
import { useForm } from "react-hook-form";

import WorkflowIconPicker from "@/features/workflows/components/workflow-modal/WorkflowIconPicker";
import { DEFAULT_WORKFLOW_ICON_COLOR } from "@/features/workflows/constants/workflowIconStyle";
import {
  getDefaultFormValues,
  type WorkflowFormData,
} from "@/features/workflows/schemas/workflowFormSchema";
import { glyphLabel, StateMark } from "./TaskGlyph";
import type { Task } from "./taskModel";

/** A GAIA task's icon, pressed to choose one. Until then it is the mark its row has in the list. */
export default function TaskIcon({
  task,
  onChange,
}: {
  task: Task;
  onChange: (icon: Task["icon"]) => void;
}) {
  const { icon } = task;
  const { control, watch } = useForm<WorkflowFormData>({
    defaultValues: {
      ...getDefaultFormValues(),
      icon: icon?.name ?? null,
      icon_color: icon?.color ?? null,
    },
  });
  const latest = useRef(onChange);
  latest.current = onChange;

  useEffect(() => {
    const subscription = watch((form) =>
      latest.current(
        form.icon || form.icon_color
          ? {
              name: form.icon ?? undefined,
              color: form.icon_color ?? DEFAULT_WORKFLOW_ICON_COLOR,
            }
          : undefined,
      ),
    );
    return () => subscription.unsubscribe();
  }, [watch]);

  return (
    <div
      title={
        icon?.name
          ? "Change icon"
          : `${glyphLabel(task)}. Press to choose an icon.`
      }
      className="w-fit"
    >
      <WorkflowIconPicker
        control={control}
        emptyIcon={<StateMark task={task} />}
      />
    </div>
  );
}
