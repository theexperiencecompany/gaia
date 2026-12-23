import {
  MAX_FILE_SIZE_BYTES,
  MAX_FILES,
  SUPPORTED_FILE_TYPES_LABEL,
} from "@shared/constants/attachments";

/** The attach menu's description: the limits a user would otherwise only learn from a rejection. */
export const ATTACHMENT_LIMITS_HINT = `Up to ${MAX_FILES} files per message, ${MAX_FILE_SIZE_BYTES / (1024 * 1024)}MB each. ${SUPPORTED_FILE_TYPES_LABEL}.`;

/** Pastes longer than this become a .txt attachment instead of inline text,
 *  keeping the composer responsive and routing big content through the file
 *  pipeline (same approach as Claude's paste-to-attachment). */
export const LARGE_PASTE_THRESHOLD_CHARS = 10_000;

export const PASTED_TEXT_FILENAME = "pasted-text.txt";

/** Artifact content types the file viewer can render as a preview, not just source. */
export const PREVIEWABLE_CONTENT_TYPES = new Set([
  "text/markdown",
  "text/html",
  "text/x-latex",
]);
