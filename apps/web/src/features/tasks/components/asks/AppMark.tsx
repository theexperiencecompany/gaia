import Image from "next/image";

import { AppIcon } from "@/features/tasks/components/AppIcon";
import { TaskGlyph } from "@/features/tasks/components/TaskGlyph";
import type { AskingTask } from "@/features/tasks/model/askModel.types";

/** The apps that have a Mac icon of their own, by their integration id. */
const MAC_ICONS: Record<string, string> = {
  gaia: "gaia",
  gmail: "mail",
  slack: "slack",
  github: "github",
  notion: "notion",
  googlecalendar: "calendar",
  googledrive: "drive",
  linear: "linear",
  figma: "figma",
};

/** An app as its Mac icon, or its logo when it has none. */
export function AppMark({ id, size }: { id: string; size: number }) {
  if (!(id in MAC_ICONS)) return <AppIcon id={id} size={size} />;
  return (
    <Image
      src={`/images/icons/macos/${MAC_ICONS[id]}.webp`}
      alt=""
      width={size}
      height={size}
      className="shrink-0 self-start select-none"
      draggable={false}
    />
  );
}

/** What an ask leads with: the app it came from, or the task's own mark. */
export function AskMark({ task, size }: { task: AskingTask; size: number }) {
  const { ask } = task;
  const app = ask.mail || ask.draft ? "gmail" : task.apps[0]?.id;
  if (!app || task.icon?.name) return <TaskGlyph task={task} />;
  return <AppMark id={app} size={size} />;
}
