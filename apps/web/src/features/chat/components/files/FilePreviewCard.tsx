"use client";

import { Cancel01Icon, Undo02Icon } from "@icons";
import type { ReactNode } from "react";
import { useState } from "react";
import { Press } from "@/components/card-kit/press";
import { FileCornerButton } from "@/features/chat/components/files/FileCornerButton";
import {
  FileLine,
  type FileLineProps,
} from "@/features/chat/components/files/FileLine";
import { cn } from "@/lib/utils";

interface FilePreviewCardProps extends Omit<FileLineProps, "isHovered"> {
  /** What is in it, at a glance. */
  preview: ReactNode;
  onPress?: () => void;
  /** Leaves it behind; unset where it has to go along. */
  onLeaveOut?: () => void;
  /** It was left behind, and this takes it along again. */
  onPutBack?: () => void;
}

/** A file as a sheet to look at before it goes somewhere: what is in it, over what it is. */
export function FilePreviewCard({
  preview,
  onPress,
  onLeaveOut,
  onPutBack,
  ...file
}: Readonly<FilePreviewCardProps>) {
  const [isHovered, setIsHovered] = useState(false);
  const { name } = file;
  return (
    <div
      className="group/file relative w-full rounded-2xl bg-control transition-colors hover:bg-control-hover"
      onMouseEnter={() => setIsHovered(true)}
      onMouseLeave={() => setIsHovered(false)}
    >
      <div className={cn("space-y-2 p-1.5 pb-2", onPutBack && "opacity-45")}>
        <div
          aria-hidden
          className="h-32 overflow-hidden rounded-xl bg-inset select-none"
        >
          {preview}
        </div>
        <div className="flex items-center gap-2.5 px-1">
          <FileLine {...file} isHovered={isHovered} />
        </div>
      </div>
      {onPress && (
        // Over the card and not around it: what is drawn in it can hold buttons of its own.
        <Press
          aria-label={`Open ${name}`}
          title={name}
          onPress={onPress}
          className="absolute inset-0 rounded-2xl"
        />
      )}
      {onLeaveOut && (
        <FileCornerButton
          isQuiet
          label={`Leave ${name} out`}
          onPress={onLeaveOut}
        >
          <Cancel01Icon size={12} />
        </FileCornerButton>
      )}
      {onPutBack && (
        <FileCornerButton label={`Put ${name} back`} onPress={onPutBack}>
          <Undo02Icon size={12} />
        </FileCornerButton>
      )}
    </div>
  );
}
