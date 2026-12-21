/** Browser-automation card payloads, carried as `browser_task_data` tool_data on a work item. */

import type {
  BrowserTaskDataCard,
  HandoffMode,
  HandoffStatus,
  SensitiveCategory,
} from "../api/generated";

export type {
  BrowserHandoffSnapshot,
  BrowserResultSnapshot,
  BrowserSessionSnapshot,
  BrowserSessionStatus,
  BrowserStepSnapshot,
} from "../api/generated";

export type BrowserHandoffStatus = HandoffStatus;

export type BrowserSensitiveCategory = SensitiveCategory;

export type BrowserTaskSnapshot = BrowserTaskDataCard["data"];

/** The hand-off mode in which the user acts on the live page; a reply hand-off is answered in chat. */
export const HANDOFF_TAKE_OVER = "take_over" satisfies HandoffMode;
