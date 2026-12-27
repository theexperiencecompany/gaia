"use client";

import type { AskFile } from "@shared/api/generated";

import { LazyArtifactRenderer } from "@/features/artifacts/LazyArtifactRenderer";
import { ArtifactFrame } from "@/features/chat/components/artifacts/ArtifactViewer";
import FileViewerPanel from "@/features/chat/components/artifacts/FileViewerPanel";
import { useFileText } from "@/features/chat/hooks/useFileText";
import { MascotSpinner } from "@/features/mascot/components/MascotSpinner";
import {
  useAskFilePages,
  useAskFileUrl,
} from "@/features/tasks/hooks/useAskFiles";

/** A document page by page: a phone has no viewer of its own for it inside a page. */
function PagesViewer({ file }: { file: AskFile }) {
  const { url, hasFailed } = useAskFileUrl(file);
  const { data, isError } = useAskFilePages(file);
  return (
    <FileViewerPanel
      source={{
        kind: "held",
        url,
        hasFailed: hasFailed || isError,
        pages: data?.pictures,
        pageCount: file.pages ?? undefined,
      }}
      filename={file.name}
      contentType={file.type}
      sizeBytes={file.size_bytes ?? undefined}
    />
  );
}

function ArtifactFileViewer({ file }: { file: AskFile }) {
  const { url, hasFailed } = useAskFileUrl(file);
  const { text } = useFileText({ kind: "held", url, hasFailed });
  return (
    <ArtifactFrame title={file.name}>
      {hasFailed && (
        <p className="p-6 text-sm text-danger">Couldn't load this</p>
      )}
      {text !== null && <LazyArtifactRenderer program={text} />}
      {text === null && !hasFailed && (
        <div className="flex justify-center p-10">
          <MascotSpinner size="inline" />
        </div>
      )}
    </ArtifactFrame>
  );
}

function PlainFileViewer({ file }: { file: AskFile }) {
  const { url, hasFailed } = useAskFileUrl(file);
  return (
    <FileViewerPanel
      source={{ kind: "held", url, hasFailed }}
      filename={file.name}
      contentType={file.type}
      sizeBytes={file.size_bytes ?? undefined}
    />
  );
}

/** A file of an ask opened large, as files open in a chat. */
export function AskFileViewer({ file }: { file: AskFile }) {
  if (file.artifact) return <ArtifactFileViewer file={file} />;
  if (file.render === "pdf") return <PagesViewer file={file} />;
  return <PlainFileViewer file={file} />;
}
