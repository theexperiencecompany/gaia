import type { McpAppData } from "../api/generated";
import type { McpAppHost } from "../cards/mcp-app-host.types";

export interface EmbedViews {
  artifact: {
    program: string;
    isStreaming: boolean;
    density: "card" | "page";
  };
  "mcp-app": McpAppData;
}

export type EmbedView = keyof EmbedViews;

export type EmbedCall = {
  [K in keyof McpAppHost]: {
    type: "call";
    id: number;
    method: K;
    args: Parameters<McpAppHost[K]>;
  };
}[keyof McpAppHost];

/** What the page tells the app. */
export type EmbedMessage = { type: "height"; height: number } | EmbedCall;

export type EmbedReply =
  | { id: number; result: unknown }
  | { id: number; error: string };
