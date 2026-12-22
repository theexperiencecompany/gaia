import type { ArtifactRegistryEntry } from "@shared/api/generated";
import type { SessionFile } from "@shared/chat";

export type {
  ImageData,
  WorkflowDraftData,
} from "@shared/api/generated";

/** A stored registry entry as the client holds it: stamped with its conversation. */
export const fromRegistryEntries = (
  entries: ArtifactRegistryEntry[],
  sessionId: string,
): SessionFile[] =>
  entries.map((entry) => ({
    session_id: sessionId,
    path: entry.path,
    size_bytes: entry.size_bytes ?? 0,
    mtime: entry.mtime ?? undefined,
    content_type: entry.content_type,
    body: entry.body,
  }));
