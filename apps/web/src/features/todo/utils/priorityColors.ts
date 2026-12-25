import { Priority } from "@shared/types";

/**
 * Canonical priority → text-color mapping.
 * Single source shared by TodoItem and the sidebar variants — do not re-declare
 * local copies.
 */
export const priorityTextColors: Record<Priority, string> = {
  [Priority.HIGH]: "var(--color-tag-red)",
  [Priority.MEDIUM]: "var(--color-tag-yellow)",
  [Priority.LOW]: "var(--color-tag-blue)",
  [Priority.NONE]: "var(--color-ink-faint)",
} as const;
