"use client";

import { PencilEdit02Icon, Tick02Icon } from "@icons";
import { useEffect, useRef } from "react";
import { Press } from "@/components/card-kit/press";

interface MascotMenuPopoverProps {
  readonly x: number;
  readonly y: number;
  readonly name: string;
  readonly onCustomise: () => void;
  readonly held?:
    | { label: string; isHeld: boolean; onChange: (isHeld: boolean) => void }
    | undefined;
  readonly onClose: () => void;
}

export default function MascotMenuPopover({
  x,
  y,
  name,
  onCustomise,
  held,
  onClose,
}: MascotMenuPopoverProps) {
  const menuRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const onPointerDown = (event: MouseEvent) => {
      if (menuRef.current && !menuRef.current.contains(event.target as Node)) {
        onClose();
      }
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    document.addEventListener("mousedown", onPointerDown);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("mousedown", onPointerDown);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [onClose]);

  const itemClassName =
    "relative flex w-full cursor-pointer items-center gap-2 rounded-lg px-2 py-1.5 text-left text-sm text-ink-muted outline-hidden select-none hover:bg-tint! hover:text-ink-strong";

  return (
    <div
      ref={menuRef}
      role="menu"
      style={{ left: x, top: y }}
      className="fixed z-menu min-w-44 overflow-hidden rounded-2xl bg-glass p-1.5 floats"
    >
      <Press
        role="menuitem"
        className={itemClassName}
        onPress={() => {
          onClose();
          onCustomise();
        }}
      >
        <PencilEdit02Icon className="size-4 shrink-0" />
        <span>Customise {name}</span>
      </Press>
      {held && (
        <Press
          role="menuitemcheckbox"
          aria-checked={held.isHeld}
          className={itemClassName}
          onPress={() => {
            onClose();
            held.onChange(!held.isHeld);
          }}
        >
          <span className="flex size-4 shrink-0 items-center justify-center">
            {held.isHeld && <Tick02Icon className="size-4" />}
          </span>
          <span>{held.label}</span>
        </Press>
      )}
    </div>
  );
}
