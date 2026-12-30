"use client";

import { useEffect, useState } from "react";
import { clientLazy } from "@/lib/clientLazy";
import { useWhatsNewStore } from "@/stores/whatsNewStore";

const CommandMenu = clientLazy(
  () => import("@/features/search/components/CommandMenu"),
);

const WhatsNewModal = clientLazy(() =>
  import("@/features/whats-new/components/WhatsNewModal").then((m) => ({
    default: m.WhatsNewModal,
  })),
);

/** The app shell's floating surfaces, each reading paid-only data and loaded on first open. */
export function PaidShellOverlays() {
  const [commandMenuOpen, setCommandMenuOpen] = useState(false);
  const [hasOpenedCommandMenu, setHasOpenedCommandMenu] = useState(false);
  const whatsNewOpen = useWhatsNewStore((s) => s.isModalOpen);
  const [hasOpenedWhatsNew, setHasOpenedWhatsNew] = useState(false);

  if (whatsNewOpen && !hasOpenedWhatsNew) {
    setHasOpenedWhatsNew(true);
  }

  // Catch the first Cmd/Ctrl+K before CommandMenu's chunk mounts; once mounted,
  // CommandMenu owns the toggle listener itself.
  useEffect(() => {
    if (hasOpenedCommandMenu) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "k" && (e.metaKey || e.ctrlKey)) {
        e.preventDefault();
        setHasOpenedCommandMenu(true);
        setCommandMenuOpen(true);
      }
    };
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, [hasOpenedCommandMenu]);

  return (
    <>
      {hasOpenedWhatsNew && <WhatsNewModal />}
      {hasOpenedCommandMenu && (
        <CommandMenu open={commandMenuOpen} onOpenChange={setCommandMenuOpen} />
      )}
    </>
  );
}
