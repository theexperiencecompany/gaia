import { ActionMenu, Box, FileCard } from "@card-kit";
import { useSessionFile, useSessionFiles } from "@card-kit/app";
import { useMemo } from "react";
import type { SessionFile, SessionFileEvent } from "../artifacts/types";
import { getExtension } from "./file-types";

const EXT_CONTENT_TYPE: Record<string, string> = {
  html: "text/html",
  htm: "text/html",
  md: "text/markdown",
  markdown: "text/markdown",
  tex: "text/x-latex",
  json: "application/json",
  csv: "text/csv",
  txt: "text/plain",
  png: "image/png",
  jpg: "image/jpeg",
  jpeg: "image/jpeg",
  gif: "image/gif",
  webp: "image/webp",
  svg: "image/svg+xml",
  pdf: "application/pdf",
};

function basename(path: string): string {
  return path.split("/").pop() || path;
}

function contentTypeOf(file: SessionFile, filename: string): string {
  return (
    file.content_type ||
    EXT_CONTENT_TYPE[getExtension(filename)] ||
    "application/octet-stream"
  );
}

/**
 * One entry per path, the last event winning and removed files dropped. A card
 * stores path references; the conversation's own list holds the full data.
 */
function currentFiles(
  events: SessionFileEvent[],
  known: Record<string, SessionFile>,
): SessionFile[] {
  const byPath = new Map<string, SessionFile>();
  for (const event of events) {
    if (!event?.session_id || !event.path) continue;
    if (event.event === "remove") byPath.delete(event.path);
    else byPath.set(event.path, known[event.path] ?? event);
  }
  return Array.from(byPath.values());
}

function SessionFileCard({ file }: Readonly<{ file: SessionFile }>) {
  const name = basename(file.path);
  const contentType = contentTypeOf(file, name);
  const view = useSessionFile({ file, name, contentType });
  return (
    <>
      {view.panel}
      <FileCard
        name={name}
        mimeType={contentType}
        sizeBytes={file.size_bytes}
        onPress={view.open}
        actions={
          <ActionMenu
            aria-label={`Actions for ${name}`}
            actions={view.actions}
            isPending={view.isPending}
            onOpenChange={view.onMenuOpenChange}
          />
        }
      />
    </>
  );
}

/** The files a reply made or changed. */
export function FileListCard({
  events,
}: Readonly<{ events: SessionFileEvent[] }>) {
  const conversationId = events.find((e) => e?.session_id)?.session_id ?? "";
  const known = useSessionFiles(conversationId);
  const files = useMemo(() => currentFiles(events, known), [events, known]);

  if (files.length === 0) return null;
  return (
    <Box className="mt-3 flex flex-wrap gap-2">
      {files.map((file) => (
        <SessionFileCard key={file.path} file={file} />
      ))}
    </Box>
  );
}
