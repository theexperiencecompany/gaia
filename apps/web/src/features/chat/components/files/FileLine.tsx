"use client";

import { Spinner } from "@heroui/react";
import {
  getFileTypeExtension,
  getFormattedFileType,
} from "@shared/cards/file-types";
import { formatFileSize } from "@shared/utils";
import Image from "next/image";
import { FileTypeIcon } from "@/features/chat/components/files/FileTypeIcon";
import { isPrivateBlobUrl } from "@/lib/privateBlob";

const ICON_SIZE = 36;

export interface FileLineProps {
  name: string;
  /** MIME type when known; the extension of `name` is the fallback. */
  mimeType?: string;
  sizeBytes?: number;
  /** Shown in place of the type icon (composer image uploads). */
  thumbnailUrl?: string;
  isUploading?: boolean;
  /** The one thing said under the name, in place of its size or type. */
  fact?: string;
  /** What a press does, said in place of that while it is pointed at; unset when it does nothing. */
  hint?: string;
  isHovered?: boolean;
}

function LineIcon({
  name,
  mimeType = "",
  thumbnailUrl,
  isUploading,
  isHovered,
}: Readonly<FileLineProps>) {
  if (isUploading)
    return (
      <span className="flex size-9 shrink-0 items-center justify-center">
        <Spinner size="sm" />
      </span>
    );
  if (thumbnailUrl)
    return (
      <Image
        src={thumbnailUrl}
        unoptimized={isPrivateBlobUrl(thumbnailUrl)}
        alt={name}
        width={ICON_SIZE}
        height={ICON_SIZE}
        className="size-9 shrink-0 rounded-lg object-cover outline outline-1 -outline-offset-1 outline-line"
      />
    );
  return (
    <FileTypeIcon
      extension={getFileTypeExtension(mimeType, name)}
      size={ICON_SIZE}
      isHovered={isHovered}
    />
  );
}

/** What a file is, on one line of its card: its icon, its name and one fact. */
export function FileLine(props: Readonly<FileLineProps>) {
  const { name, mimeType = "", sizeBytes, isUploading, fact, hint } = props;
  const sizeLabel =
    sizeBytes !== undefined
      ? formatFileSize(sizeBytes)
      : getFormattedFileType(mimeType, name);
  return (
    <>
      <LineIcon {...props} />
      <span className="flex min-w-0 flex-1 flex-col text-left">
        <span title={name} className="truncate text-sm font-medium text-ink">
          {name}
        </span>
        <span
          className={
            hint
              ? "text-xs text-ink-muted tabular-nums group-hover/file:hidden"
              : "text-xs text-ink-muted tabular-nums"
          }
        >
          {isUploading ? "Uploading" : (fact ?? sizeLabel)}
        </span>
        {hint && (
          <span className="hidden text-xs text-ink-faint group-hover/file:inline">
            {hint}
          </span>
        )}
      </span>
    </>
  );
}
