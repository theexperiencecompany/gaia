import type { ReactNode } from "react";

import RightSidebarSlot, {
  RightSidebarSlotProvider,
} from "@/components/layout/sidebar/RightSidebarSlot";

/**
 * The Tasks design with the app's real right sidebar beside it. It leaves the rest
 * of the shell out, so the demo opens without an API or a signed-in user.
 */
export default function TasksDevLayout({ children }: { children: ReactNode }) {
  return (
    <RightSidebarSlotProvider>
      <div className="dark relative flex h-dvh w-full overflow-clip bg-primary-bg">
        <div className="h-full min-w-0 flex-1 overflow-y-auto">{children}</div>
        <RightSidebarSlot />
      </div>
    </RightSidebarSlotProvider>
  );
}
