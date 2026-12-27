export type McpDisplayMode = "inline" | "fullscreen";

export interface McpToolResult {
  content: Array<{ type: string; text?: string; [key: string]: unknown }>;
  is_error?: boolean;
}

export interface McpResources {
  resources: Array<{ uri: string; name: string; [key: string]: unknown }>;
  next_cursor?: string;
}

export interface McpResourceTemplates {
  resource_templates: Array<{
    uriTemplate: string;
    name: string;
    [key: string]: unknown;
  }>;
  next_cursor?: string;
}

export interface McpResourceContents {
  contents: Array<{
    uri: string;
    mimeType?: string;
    text?: string;
    blob?: string;
    [key: string]: unknown;
  }>;
}

export interface McpPrompts {
  prompts: Array<{
    name: string;
    description?: string;
    [key: string]: unknown;
  }>;
  next_cursor?: string;
}

/** What an MCP app inside a chat card may ask of GAIA. */
export interface McpAppHost {
  callTool(name: string, args: unknown): Promise<McpToolResult>;
  listResources(cursor?: string): Promise<McpResources>;
  listResourceTemplates(cursor?: string): Promise<McpResourceTemplates>;
  readResource(uri: string): Promise<McpResourceContents>;
  listPrompts(cursor?: string): Promise<McpPrompts>;
  openLink(url: string): Promise<void>;
  /** Put text in the user's composer draft; an MCP app never sends a message on their behalf. */
  sendMessage(text: string): Promise<void>;
}

interface Listing {
  server_url: string;
  cursor?: string;
}

/** The API's MCP proxy routes, sent by each app's own client. */
export interface McpProxyRoutes {
  toolCall(body: {
    server_url: string;
    tool_name: string;
    arguments: Record<string, unknown>;
  }): Promise<unknown>;
  resources(body: Listing): Promise<unknown>;
  resourceTemplates(body: Listing): Promise<unknown>;
  readResource(body: { server_url: string; uri: string }): Promise<unknown>;
  prompts(body: Listing): Promise<unknown>;
}
