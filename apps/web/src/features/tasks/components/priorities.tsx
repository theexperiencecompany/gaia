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
    color: "text-red-400",
  },
  {
    key: "medium",
    label: "Medium priority",
    inMenu: "Medium",
    icon: FLAG,
    color: "text-amber-400",
  },
  {
    key: "low",
    label: "Low priority",
    inMenu: "Low",
    icon: FLAG,
    color: "text-blue-400",
  },
  { key: "none", label: "No priority", inMenu: "None", icon: FLAG },
];
