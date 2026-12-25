import type { CallToolResult } from "@modelcontextprotocol/sdk/types.js";

/** A tool's stored result in the shape an MCP App reads: text, a content list, or any other JSON as text. */
export function toCallToolResult(result: unknown): CallToolResult | undefined {
  if (result == null) return undefined;
  if (Array.isArray(result))
    return { content: result as CallToolResult["content"] };
  if (
    typeof result === "object" &&
    "content" in result &&
    Array.isArray(result.content)
  )
    return result as CallToolResult;
  const text = typeof result === "string" ? result : JSON.stringify(result);
  return { content: [{ type: "text", text }] };
}
