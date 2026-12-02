"use client";

import { LinkButton } from "@/components/shared/LinkButton";
import TasksBoard from "../TasksBoard";
import type { Task } from "../taskModel";
import { PARITY_PATH } from "./realPaths";
import UserSwitch, { type UserOption } from "./UserSwitch";

/** One user's migrated tasks in the Tasks UI, with a switch for the other user and a link to the before/after table. */
export default function RealTasks({
  users,
  current,
  tasks,
  openId,
}: {
  users: UserOption[];
  current: number;
  tasks: Task[];
  openId?: string;
}) {
  return (
    <TasksBoard
      key={current}
      initialTasks={tasks}
      initialOpenId={openId}
      belowHeading={
        <div className="flex items-center justify-between gap-3">
          <UserSwitch users={users} current={current} />
          <LinkButton
            href={`${PARITY_PATH}?user=${current}`}
            size="sm"
            variant="quiet"
            tone="muted"
            hoverTone="bright"
          >
            Before and after
          </LinkButton>
        </div>
      }
    />
  );
}
