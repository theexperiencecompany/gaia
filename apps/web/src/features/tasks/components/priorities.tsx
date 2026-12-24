import { Flag02Icon } from "@icons";
import type { Choice } from "@/features/tasks/components/Property";
import type { Priority } from "@/features/tasks/model/taskModel.types";

const FLAG = <Flag02Icon className="size-4" />;

export const PRIORITIES: Choice<Priority>[] = [
  {
    key: "high",
    label: "High priority",
    inMenu: "High",
    icon: FLAG,
    color: "text-danger",
  },
  {
    key: "medium",
    label: "Medium priority",
    inMenu: "Medium",
    icon: FLAG,
    color: "text-warning",
  },
  {
    key: "low",
    label: "Low priority",
    inMenu: "Low",
    icon: FLAG,
    color: "text-tag-blue",
  },
  { key: "none", label: "No priority", inMenu: "None", icon: FLAG },
];
