/** Client-side attachment rules. Size matches the backend /upload cap
 *  (MAX_UPLOAD_BYTES); the type list is a stricter subset of the backend
 *  allowlist (app/utils/upload_validation.py). */
export const MAX_FILE_SIZE_BYTES = 10 * 1024 * 1024;
export const MAX_FILES = 5;
export const ALLOWED_FILE_TYPES = [
  "image/jpeg",
  "image/png",
  "image/gif",
  "image/webp",
  "image/bmp",
  "application/pdf",
  "text/plain",
  "text/markdown",
  "text/csv",
  "text/rtf",
  "application/json",
  "application/epub+zip",
  "application/vnd.oasis.opendocument.text",
  "application/vnd.oasis.opendocument.spreadsheet",
  "application/vnd.oasis.opendocument.presentation",
  "application/msword",
  "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
  "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
  "application/vnd.openxmlformats-officedocument.presentationml.presentation",
];

/** Human summary of ALLOWED_FILE_TYPES, shown before and when a pick is rejected. */
export const SUPPORTED_FILE_TYPES_LABEL =
  "Supported: images, PDF, Word, Excel, PowerPoint, OpenDocument, EPUB, and text files (TXT, Markdown, CSV, RTF, JSON)";
