import { ApiError } from "../api/apiError";
import type { McpAppData } from "../api/generated";
import type { McpAppHost, McpProxyRoutes } from "./mcp-app-host.types";

/** The spellings one MCP server may answer on: with a trailing slash or without. */
function serverUrls(serverUrl: string): string[] {
  const url = serverUrl.trim();
  const bare = url.replace(/\/$/, "");
  return Array.from(new Set([url, bare, `${bare}/`]));
}

function errorText(error: unknown): string {
  if (error instanceof ApiError)
    return error.envelope?.message ?? error.message;
  return error instanceof Error ? error.message : "MCP tool call failed";
}

function toolArguments(args: unknown): Record<string, unknown> {
  return args && typeof args === "object" && !Array.isArray(args)
    ? (args as Record<string, unknown>)
    : {};
}

/** A host whose server is the card's own, so the app inside cannot name another. */
export function createMcpAppHost(
  { server_url: serverUrl }: Pick<McpAppData, "server_url">,
  routes: McpProxyRoutes,
  app: Pick<McpAppHost, "openLink" | "sendMessage">,
): McpAppHost {
  // The API's rows are open objects, narrowed here to the fields a card reads.
  async function ask<T>(
    send: (server_url: string) => Promise<unknown>,
  ): Promise<T> {
    let failure: unknown;
    for (const url of serverUrls(serverUrl)) {
      try {
        return (await send(url)) as T;
      } catch (error) {
        failure = error;
      }
    }
    throw new Error(errorText(failure));
  }

  return {
    ...app,
    callTool: (name, args) =>
      ask((server_url) =>
        routes.toolCall({
          server_url,
          tool_name: name,
          arguments: toolArguments(args),
        }),
      ),
    listResources: (cursor) =>
      ask((server_url) => routes.resources({ server_url, cursor })),
    listResourceTemplates: (cursor) =>
      ask((server_url) => routes.resourceTemplates({ server_url, cursor })),
    readResource: (uri) =>
      ask((server_url) => routes.readResource({ server_url, uri })),
    listPrompts: (cursor) =>
      ask((server_url) => routes.prompts({ server_url, cursor })),
  };
}
