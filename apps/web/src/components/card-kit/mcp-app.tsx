import type { McpAppData } from "@shared/api/generated";
import { createMcpAppHost } from "@shared/cards/mcp-app-host";
import type { McpProxyRoutes } from "@shared/cards/mcp-app-host.types";
import dynamic from "next/dynamic";
import { useMemo } from "react";
import { MCPAppLoading } from "@/features/chat/components/tools/MCPAppLoading";
import { api } from "@/lib/api/typed";
import { sanitizeRedirectUrl } from "@/lib/url-safety";
import { useComposerTextActions } from "@/stores/composerStore";
import { openUrl } from "./notifications";

// @mcp-ui/client ships its own zod, whose eval probe the CSP reports; load it only when an MCP app renders.
// Its own loading card keeps the suspend local instead of blanking the surrounding messages.
const MCPAppRenderer = dynamic(
  () =>
    import("@/features/chat/components/tools/MCPAppRenderer").then(
      (m) => m.MCPAppRenderer,
    ),
  { ssr: false, loading: MCPAppLoading },
);

const silent = true;
const routes: McpProxyRoutes = {
  toolCall: (body) => api.post("/api/v1/mcp/proxy/tool-call", { body, silent }),
  resources: (body) =>
    api.post("/api/v1/mcp/proxy/resources/list", { body, silent }),
  resourceTemplates: (body) =>
    api.post("/api/v1/mcp/proxy/resources/templates/list", { body, silent }),
  readResource: (body) =>
    api.post("/api/v1/mcp/proxy/resources/read", { body, silent }),
  prompts: (body) =>
    api.post("/api/v1/mcp/proxy/prompts/list", { body, silent }),
};

/** A tool's own interface, running sandboxed in the chat. */
export function McpApp({ data }: Readonly<{ data: McpAppData }>) {
  const { server_url } = data;
  const { appendToInputText } = useComposerTextActions();
  const host = useMemo(
    () =>
      createMcpAppHost({ server_url }, routes, {
        openLink: async (url) => {
          const safeUrl = sanitizeRedirectUrl(url);
          if (safeUrl) openUrl(safeUrl, { newTab: true });
        },
        sendMessage: async (text) => {
          appendToInputText(text);
        },
      }),
    [server_url, appendToInputText],
  );
  return (
    <MCPAppRenderer
      data={data}
      host={host}
      displayModes={["inline", "fullscreen"]}
    />
  );
}
