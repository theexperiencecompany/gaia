import type { z } from "zod";

/** Each invalid field's message, by field name; empty when the data is valid. */
export function fieldErrors(
  schema: z.ZodType,
  data: unknown,
): Record<string, string> {
  const result = schema.safeParse(data);
  if (result.success) return {};
  const errors: Record<string, string> = {};
  for (const issue of result.error.issues)
    if (issue.path[0] !== undefined)
      errors[String(issue.path[0])] = issue.message;
  return errors;
}
