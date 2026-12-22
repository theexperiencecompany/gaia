"use client";

import { PencilEdit02Icon, Settings01Icon } from "@icons";
import { useRouter } from "next/navigation";
import type { ReactNode } from "react";
import {
  ContextMenu,
  ContextMenuContent,
  ContextMenuItem,
  ContextMenuTrigger,
} from "@/components/ui/context-menu";
import { MASCOT_SETTINGS_PATH } from "@/features/mascot/config/mascot";
import { useMascot } from "@/features/mascot/hooks/useMascot";
import { useMascotStore } from "@/stores/mascotStore";

/** The menu a right-click on the user's GAIA opens. */
export function MascotMenu({ children }: Readonly<{ children: ReactNode }>) {
  const mascot = useMascot();
  const openCustomiser = useMascotStore((state) => state.openCustomiser);
  const router = useRouter();

  return (
    <ContextMenu>
      <ContextMenuTrigger asChild>{children}</ContextMenuTrigger>
      <ContextMenuContent className="rounded-2xl">
        <ContextMenuItem onSelect={openCustomiser}>
          <PencilEdit02Icon />
          Customise {mascot.name}
        </ContextMenuItem>
        <ContextMenuItem onSelect={() => router.push(MASCOT_SETTINGS_PATH)}>
          <Settings01Icon />
          Settings
        </ContextMenuItem>
      </ContextMenuContent>
    </ContextMenu>
  );
}
