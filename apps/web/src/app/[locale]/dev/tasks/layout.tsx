import type { ReactNode } from "react";

import { MainLayoutShell } from "@/components/layouts/MainLayoutShell";

/** The Tasks design renders inside the real app shell, so it shows beside the real sidebar. */
export default function TasksDevLayout({ children }: { children: ReactNode }) {
  return <MainLayoutShell>{children}</MainLayoutShell>;
}
