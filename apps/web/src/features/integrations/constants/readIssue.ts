import type { ReadIssue } from "@shared/api/generated";

/** What a connected integration's row says when GAIA could not read it the last time it tried. */
export const READ_ISSUE_LABELS: Record<ReadIssue, string> = {
  connect_failed: "GAIA couldn't connect to it",
  read_failed: "GAIA couldn't read it",
  no_read_tools: "Nothing in it GAIA can read",
};
