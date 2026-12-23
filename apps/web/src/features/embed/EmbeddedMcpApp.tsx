"use client";

import type { McpAppHost } from "@shared/cards/mcp-app-host.types";
import { MCPAppRenderer } from "@/features/chat/components/tools/MCPAppRenderer";
import { callApp, useEmbedData, useReportedHeight } from "./embedApp";

/** The phone holds the session, so everything the app inside asks for goes to it. */
const host: McpAppHost = {
  callTool: (...args) => callApp("callTool", args),
  listResources: (...args) => callApp("listResources", args),
  listResourceTemplates: (...args) => callApp("listResourceTemplates", args),
  readResource: (...args) => callApp("readResource", args),
  listPrompts: (...args) => callApp("listPrompts", args),
  openLink: (...args) => callApp("openLink", args),
  sendMessage: (...args) => callApp("sendMessage", args),
};

/** A tool's own interface, run for the phone app in the web's sandbox. */
export function EmbeddedMcpApp() {
  const data = useEmbedData<"mcp-app">();
  const content = useReportedHeight();
  if (!data) return null;
  return (
    <div ref={content} data-embed className="flow-root">
      <MCPAppRenderer data={data} host={host} displayModes={["inline"]} />
    </div>
  );
}
