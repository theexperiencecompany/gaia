/** A tool's name as people read it: "create_todo_tool" is "Create Todo". */
export const formatToolName = (toolName: string | null | undefined): string =>
  (toolName ?? "")
    .toLowerCase()
    .replace(/[_-]/g, " ")
    .replace(/\b\w/g, (char) => char.toUpperCase())
    .trim()
    .replace(/\stool$/i, "")
    .trimEnd();
