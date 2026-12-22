import type { McpAppData } from "@gaia/shared/api/generated";
import { createMcpAppHost } from "@gaia/shared/cards/mcp-app-host";
import type {
  McpAppHost,
  McpProxyRoutes,
} from "@gaia/shared/cards/mcp-app-host.types";
import type { EmbedCall } from "@gaia/shared/embed/protocol.types";
import { useMemo } from "react";
import { Linking } from "react-native";
import { useAppendToInput } from "@/features/chat/draft-store";
import { api } from "@/lib/api";
import { WebEmbed } from "./web-embed";

const PROXY = "/mcp/proxy";
const routes: McpProxyRoutes = {
  toolCall: (body) => api.post(`${PROXY}/tool-call`, body),
  resources: (body) => api.post(`${PROXY}/resources/list`, body),
  resourceTemplates: (body) =>
    api.post(`${PROXY}/resources/templates/list`, body),
  readResource: (body) => api.post(`${PROXY}/resources/read`, body),
  prompts: (body) => api.post(`${PROXY}/prompts/list`, body),
};

function perform(host: McpAppHost, call: EmbedCall): Promise<unknown> {
  switch (call.method) {
    case "callTool":
      return host.callTool(...call.args);
    case "listResources":
      return host.listResources(...call.args);
    case "listResourceTemplates":
      return host.listResourceTemplates(...call.args);
    case "readResource":
      return host.readResource(...call.args);
    case "listPrompts":
      return host.listPrompts(...call.args);
    case "openLink":
      return host.openLink(...call.args);
    case "sendMessage":
      return host.sendMessage(...call.args);
  }
}

/** A tool's own interface. It runs in the web's sandbox; this app answers its calls. */
export function McpApp({ data }: { data: McpAppData }) {
  const { server_url } = data;
  const appendToInput = useAppendToInput();
  const host = useMemo(
    () =>
      createMcpAppHost({ server_url }, routes, {
        openLink: async (url) => {
          if (/^(?:https?|mailto):/.test(url)) await Linking.openURL(url);
        },
        // The user sends it themselves: the card does not know its conversation.
        sendMessage: async (text) => appendToInput(text),
      }),
    [server_url, appendToInput],
  );
  return (
    <WebEmbed
      view="mcp-app"
      data={data}
      onCall={(call) => perform(host, call)}
    />
  );
}
