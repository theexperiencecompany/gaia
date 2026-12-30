"use client";

import { useQuery } from "@tanstack/react-query";
import { useEffect, useState } from "react";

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
  const [address, setAddress] = useState<string>();
  useEffect(() => {
    if (!data) return;
    const made = URL.createObjectURL(
      data.slice(0, data.size, "application/pdf"),
    );
    setAddress(made);
    return () => URL.revokeObjectURL(made);
  }, [data]);

  if (isError)
    return (
      <p className="p-8 text-center text-sm text-danger">
        This PDF couldn't be read. Download it to open it.
      </p>
    );
  if (!address)
    return (
      <div className="flex h-full items-center justify-center">
        <MascotSpinner />
      </div>
    );
  return (
    <iframe title={filename} src={address} className="h-full w-full bg-sheet" />
  );
}
