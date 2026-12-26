import {
  ChatQuestion01Icon,
  CheckListIcon,
  File02Icon,
  MailBlock01Icon,
  Unlink01Icon,
  ViewOffSlashIcon,
} from "@icons";
import type { TaskNeed } from "@shared/api/generated";
import Image from "next/image";
import type { ComponentType } from "react";

import { AppIcon } from "@/features/tasks/components/AppIcon";
import { MarkTile } from "@/features/tasks/components/asks/MarkTile";
import { GaiaMark } from "@/features/tasks/components/GaiaMark";
import { TaskGlyph } from "@/features/tasks/components/TaskGlyph";
import type { AskingTask } from "@/features/tasks/model/askModel.types";

/** The apps that have a Mac icon of their own, by their integration id. */
const MAC_ICONS: Record<string, string> = {
  gmail: "mail",
  slack: "slack",
  github: "github",
  notion: "notion",
  googlecalendar: "calendar",
  googledrive: "drive",
  linear: "linear",
  figma: "figma",
};

/** What an ask is, for one that comes from no single app. */
const KIND_ICONS: Record<TaskNeed, ComponentType> = {
  approval: CheckListIcon,
  question: ChatQuestion01Icon,
  draft: File02Icon,
  read: File02Icon,
  blind: ViewOffSlashIcon,
  broken_link: Unlink01Icon,
  connect: Unlink01Icon,
  reconnect: Unlink01Icon,
  undelivered: MailBlock01Icon,
};

/** Room a logo keeps round it, so it stands no bigger than a Mac icon of the same size. */
const LOGO_SHARE = 0.8;

/** An app as its Mac icon, or its logo when it has none; GAIA is the user's own. */
export function AppMark({ id, size }: { id: string; size: number }) {
  if (id === "gaia") return <GaiaMark size={size} />;
  if (!(id in MAC_ICONS))
    return <AppIcon id={id} size={Math.round(size * LOGO_SHARE)} />;
  return (
    <Image
      src={`/images/icons/macos/${MAC_ICONS[id]}.webp`}
      alt=""
      width={size}
      height={size}
      className="shrink-0 select-none"
      draggable={false}
    />
  );
}

/** What an ask leads with: the icon you gave its task, the app it came from, or what it is. */
export function AskMark({ task, size }: { task: AskingTask; size: number }) {
  const { ask } = task;
  if (task.icon?.name) return <TaskGlyph task={task} />;
  const app = ask.app ?? ask.connects;
  if (app) return <AppMark id={app} size={size} />;
  const Icon = KIND_ICONS[ask.kind];
  return (
    <MarkTile size={size}>
      <Icon />
    </MarkTile>
  );
}
