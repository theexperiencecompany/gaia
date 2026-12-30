import type { McpAppData } from "@shared/api/generated";
import { createMcpAppHost } from "@shared/cards/mcp-app-host";
import type { McpProxyRoutes } from "@shared/cards/mcp-app-host.types";
import { useMemo } from "react";
import { MCPAppLoading } from "@/features/chat/components/tools/MCPAppLoading";
import { api } from "@/lib/api/typed";
import { clientLazy } from "@/lib/clientLazy";
import { openUrl } from "@/lib/open-url";
import { useComposerTextActions } from "@/stores/composerStore";

// @mcp-ui/client ships its own zod, whose eval probe the CSP reports; load it only when an MCP app renders.
// Its own loading card keeps the suspend local instead of blanking the surrounding messages.
const MCPAppRenderer = clientLazy(
  () =>
    import("@/features/chat/components/tools/MCPAppRenderer").then((m) => ({
      default: m.MCPAppRenderer,
    })),
  <MCPAppLoading />,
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
        openLink: async (url) => openUrl(url, { newTab: true }),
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
