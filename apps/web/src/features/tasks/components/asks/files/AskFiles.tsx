"use client";

import type { AskFile } from "@shared/api/generated";

import { FilePreviewCard } from "@/features/chat/components/files/FilePreviewCard";
import { useSidebarPreview } from "@/features/chat/hooks/useSidebarPreview";
import { AskFileLook } from "@/features/tasks/components/asks/files/AskFileLook";
import { AskFileViewer } from "@/features/tasks/components/asks/files/AskFileViewer";
import {
  AskFilesContext,
  useAskFilesScope,
  useSaveAskFile,
} from "@/features/tasks/hooks/useAskFiles";
import { factOf, isShownHere } from "@/features/tasks/model/askFiles";

/** One file of an ask: what is in it at a glance, all of it when pressed, and a cross to leave it behind. */
function AskFileCard({ file }: { file: AskFile }) {
  const scope = useAskFilesScope();
  const { edits } = scope;
  const save = useSaveAskFile(file);
  const viewer = useSidebarPreview(
    // The panel is drawn elsewhere on the page, so what it reads by goes along.
    <AskFilesContext.Provider value={scope}>
      <AskFileViewer file={file} />
    </AskFilesContext.Provider>,
  );
  const isShown = isShownHere(file);
  const open = isShown ? viewer.open : () => void save();
  const hint = isShown ? "Click to open" : "Click to save";
  const isOut = edits?.isOut(file.id) ?? false;
  const canLeaveOut = file.can_leave_out && edits !== undefined;
  return (
    <>
      {viewer.panel}
      <FilePreviewCard
        name={file.name}
        // An artifact is no file of a kind; its look says what it is.
        mimeType={file.artifact ? undefined : file.type}
        sizeBytes={file.size_bytes ?? undefined}
        preview={<AskFileLook file={file} />}
        fact={isOut ? "Left out" : factOf(file)}
        hint={file.can_open ? hint : undefined}
        onPress={file.can_open ? open : undefined}
        onLeaveOut={
          canLeaveOut && !isOut ? () => edits.leaveOut(file.id) : undefined
        }
        onPutBack={
          canLeaveOut && isOut ? () => edits.putBack(file.id) : undefined
        }
      />
    </>
  );
}

/** What goes with a mail, or what GAIA made: every file as a card. */
export function AskFiles({ files }: { files: AskFile[] }) {
  if (files.length === 0) return null;
  return (
    <ul className="flex flex-wrap gap-2.5 pt-1.5">
      {files.map((file) => (
        <li key={file.id} className="w-52 max-w-full @max-xs:w-full">
          <AskFileCard file={file} />
        </li>
      ))}
    </ul>
  );
}
