import type { ReadIssue } from "@shared/api/generated";

/** The status chip a connected integration shows when GAIA could not read it the last time it tried. */
export const READ_ISSUE_CHIPS: Record<ReadIssue, string> = {
  connect_failed: "Couldn't connect",
  read_failed: "Can't read",
  no_read_tools: "Can't read",
  not_shared: "Not shared",
  down: "Didn't answer",
};

/** The status chip an integration whose sign-in died shows. */
export const SIGNED_OUT_CHIP = "Signed out";
