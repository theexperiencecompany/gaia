"use client";

import { useQuery } from "@tanstack/react-query";
import { useEffect, useRef } from "react";

import { sessionFilesApi } from "@/features/chat/api/sessionFilesApi";
import type { FileViewerSource } from "@/features/chat/components/artifacts/fileViewerSource";
import { MascotSpinner } from "@/features/mascot/components/MascotSpinner";

async function fetchPdf(source: FileViewerSource): Promise<Blob> {
  if (source.kind === "artifact")
    return sessionFilesApi.fetchArtifactBlob(
      source.conversationId,
      source.path,
    );
  const response = await fetch(source.url);
  if (!response.ok)
    throw new Error(`Fetching file failed with ${response.status}`);
  return response.blob();
}

/**
 * A PDF in the browser's own viewer, which does not run in a sandboxed frame. So the bytes are
 * read here and framed typed as a PDF, whatever the address says they are: no page runs from them.
 */
export function PdfBody({
  source,
  filename,
}: Readonly<{ source: FileViewerSource; filename: string }>) {
  const { data, isError } = useQuery({
    queryKey: ["file-pdf", source],
    queryFn: () => fetchPdf(source),
    retry: false,
  });
  if (isError)
    return (
      <p className="p-8 text-center text-sm text-danger">
        This PDF couldn't be read. Download it to open it.
      </p>
    );
  if (!data)
    return (
      <div className="flex h-full items-center justify-center">
        <MascotSpinner />
      </div>
    );
  return <PdfFrame pdf={data} filename={filename} />;
}

function PdfFrame({
  pdf,
  filename,
}: Readonly<{ pdf: Blob; filename: string }>) {
  const frame = useRef<HTMLIFrameElement>(null);
  useEffect(() => {
    const address = URL.createObjectURL(
      pdf.slice(0, pdf.size, "application/pdf"),
    );
    frame.current?.setAttribute("src", address);
    return () => URL.revokeObjectURL(address);
  }, [pdf]);
  return (
    <iframe ref={frame} title={filename} className="h-full w-full bg-sheet" />
  );
}
