"use client";

import { Cancel01Icon } from "@icons";
import type { ReactNode } from "react";
import { useState } from "react";
import { Press } from "@/components/card-kit/press";
import { FileCornerButton } from "@/features/chat/components/files/FileCornerButton";
import {
  FileLine,
  type FileLineProps,
} from "@/features/chat/components/files/FileLine";
import { cn } from "@/lib/utils";

/**
 * The surface the card sits on. Depth comes from one layer up: on the chat
 * page that is a card, inside the composer it is a control.
 */
const SURFACE_CLASSES = {
  page: "bg-card hover:bg-tint",
  composer: "bg-control hover:bg-control-hover",
} as const;

export type FileCardSurface = keyof typeof SURFACE_CLASSES;

export interface FileCardProps
  extends Omit<FileLineProps, "hint" | "isHovered" | "fact"> {
  surface?: FileCardSurface;
  onPress?: () => void;
  onRemove?: () => void;
  /** One overflow menu trigger, shown on hover, focus and touch screens and while its menu is open. */
  actions?: ReactNode;
}

/** One file, everywhere: composer uploads, user attachments and the files GAIA makes. */
export function FileCard({
  surface = "page",
  onPress,
  onRemove,
  actions,
  ...file
}: Readonly<FileCardProps>) {
  const [isHovered, setIsHovered] = useState(false);
  const { name } = file;
  const body = (
    <FileLine
      {...file}
      isHovered={isHovered}
      hint={onPress && "Click to open"}
    />
  );

  return (
    <div
      className={cn(
        "group/file relative flex w-64 max-w-full items-center rounded-2xl transition-colors",
        SURFACE_CLASSES[surface],
      )}
      onMouseEnter={() => setIsHovered(true)}
      onMouseLeave={() => setIsHovered(false)}
    >
      {onPress ? (
        <Press
          aria-label={`Open ${name}`}
          // A click opens the viewer without pulling focus off the composer input.
          onMouseDown={(event) => event.preventDefault()}
          onPress={onPress}
          className="flex min-w-0 flex-1 cursor-pointer items-center justify-start gap-2.5 rounded-2xl p-2 pr-3 outline-none focus-visible:ring-2 focus-visible:ring-accent"
        >
          {body}
        </Press>
      ) : (
        <div className="flex min-w-0 flex-1 items-center gap-2.5 p-2 pr-3">
          {body}
        </div>
      )}

      {actions && (
        <div className="hidden shrink-0 items-center pr-1.5 group-hover/file:flex group-focus-within/file:flex pointer-coarse:flex has-[[aria-expanded=true]]:flex">
          {actions}
        </div>
      )}

      {onRemove && (
        <FileCornerButton isQuiet label={`Remove ${name}`} onPress={onRemove}>
          <Cancel01Icon size={12} />
        </FileCornerButton>
      )}
    </div>
  );
}
