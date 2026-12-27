"use client";

import { AttachmentIcon } from "@icons";
import type { AskFile } from "@shared/api/generated";

import { useAskFilesScope } from "@/features/tasks/hooks/useAskFiles";

/** The files a closed row sends along, by name; what you left out is not among them. */
export function FileNames({ files }: { files: AskFile[] }) {
  const { edits } = useAskFilesScope();
  const names = files
    .filter(({ id }) => !edits?.isOut(id))
    .map(({ name }) => name)
    .join(", ");
  if (!names) return null;
  return (
    <p className="flex min-w-0 items-center gap-1.5 text-sm text-ink-body">
      <AttachmentIcon className="size-4 shrink-0" />
      <span title={names} className="truncate">
        {names}
      </span>
    </p>
  );
}
