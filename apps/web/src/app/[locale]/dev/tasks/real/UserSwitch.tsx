"use client";

import { usePathname, useRouter } from "next/navigation";

import Segmented from "../Segmented";

export interface UserOption {
  /** 1-based position in the data file. */
  index: number;
  taskCount: number;
}

/** Picks whose migrated tasks the page shows, by position, never by name or email. */
export default function UserSwitch({
  users,
  current,
}: {
  users: UserOption[];
  current: number;
}) {
  const router = useRouter();
  const pathname = usePathname();
  return (
    <Segmented
      label="User"
      value={String(current)}
      options={users.map((user) => ({
        key: String(user.index),
        label: `User ${user.index}, ${user.taskCount} tasks`,
      }))}
      onChange={(key) => router.replace(`${pathname}?user=${key}`)}
    />
  );
}
