"use client";

import { GaiaMark } from "@/features/tasks/components/GaiaMark";
import { TASK_ICON_MAP } from "@/features/tasks/icons/taskIconCatalog";
import type { Task } from "@/features/tasks/model/taskModel.types";
import { cn } from "@/lib/utils";

const TILE =
  "flex shrink-0 translate-y-0.5 items-center justify-center rounded-lg";

/**
 * The square every GAIA task leads with: its own icon on a tint of its colour,
 * or the user's own GAIA when it has none.
 */
export function TaskIconTile({
  icon,
  size = 28,
}: {
  icon?: Task["icon"];
  size?: number;
}) {
  const def = icon?.name ? TASK_ICON_MAP.get(icon.name) : undefined;
  if (!icon || !def) return <GaiaMark size={size} />;
  return (
    <span
      className={cn(TILE, "bg-picked-soft")}
      style={{ width: size, height: size, "--picked": icon.color }}
    >
      <def.Icon size={Math.round(size * 0.57)} className="text-picked" />
    </span>
  );
}
