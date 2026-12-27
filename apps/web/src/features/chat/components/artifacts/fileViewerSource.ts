import { sessionFilesApi } from "@/features/chat/api/sessionFilesApi";

/** Where the viewer reads a file from: GAIA's session workspace, or a plain URL (an upload). */
export type FileViewerSource =
  | {
      kind: "artifact";
      conversationId: string;
      path: string;
      /** Small textual artifacts carry their body on the event. */
      inlineBody?: string;
    }
  | { kind: "url"; url: string }
  | {
      /** Read by whoever shows it, where the address alone does not open it. */
      kind: "held";
      /** Unset while it is still being read. */
      url?: string;
      hasFailed: boolean;
      /** A document's pages as pictures, in place of the browser's own viewer. */
      pages?: string[];
      /** How many pages it has, when that is more than are shown. */
      pageCount?: number;
    };

/** The URL the browser loads the file's bytes from (images, PDFs, downloads). */
export function fileViewerSourceUrl(source: FileViewerSource): string {
  return source.kind === "artifact"
    ? sessionFilesApi.artifactUrl(source.conversationId, source.path)
    : (source.url ?? "");
}
