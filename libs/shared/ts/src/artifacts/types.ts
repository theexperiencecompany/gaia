import type {
  ArtifactDataCard,
  ArtifactFileEvent,
  ArtifactRegistryEntry,
} from "../api/generated";

/** The artifact_done tool card: where a create_artifact run stands. */
export type {
  ArtifactCard as ArtifactCardData,
  ArtifactFailureReason,
  ArtifactStatus as ArtifactCardStatus,
} from "../api/generated";

/** One artifact_data event: a file the agent wrote, or one it removed. */
export type SessionFileEvent = ArtifactDataCard["data"] & {
  /** Inline contents only cards stored before the artifact registry carry. */
  body?: string;
};

/** A file the conversation holds: a registry entry or a live file event, stamped with its conversation. */
export type SessionFile = Pick<
  ArtifactFileEvent,
  "session_id" | "path" | "size_bytes" | "content_type"
> &
  Partial<Pick<ArtifactFileEvent, "event" | "mtime">> &
  Partial<Pick<ArtifactRegistryEntry, "body">>;
