"use client";

import {
  AppBridge,
  AppFrame,
  type McpUiHostContext,
  type SandboxConfig,
} from "@mcp-ui/client";
import type { McpAppData } from "@shared/api/generated";
import type {
  McpAppHost,
  McpDisplayMode,
} from "@shared/cards/mcp-app-host.types";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ConfirmationDialog } from "@/components/shared/ConfirmationDialog";
import { MCP_APP_INITIAL_HEIGHT_PX } from "@/features/chat/constants/mcpApp";
import { toCallToolResult } from "@/features/chat/utils/callToolResult";
import { useLinkConfirmation } from "@/hooks/useLinkConfirmation";
import { getBrowserTimezone } from "@/lib/timezone";

const HOST_CAPABILITIES = {
  openLinks: {},
  serverTools: {},
  serverResources: {},
  serverPrompts: {},
  logging: {},
} as const;

const HOST_INFO = { name: "GAIA", version: "1.0.0" } as const;

function getTheme(): "dark" | "light" {
  return document.documentElement.classList.contains("dark") ? "dark" : "light";
}

interface MCPAppRendererProps {
  data: McpAppData;
  /** The API and app this card is in; read once, as the bridge starts. */
  host: McpAppHost;
  displayModes: McpDisplayMode[];
}

export function MCPAppRenderer({
  data,
  host,
  displayModes,
}: Readonly<MCPAppRendererProps>) {
  const [appHeight, setAppHeight] = useState(MCP_APP_INITIAL_HEIGHT_PX);
  const [displayMode, setDisplayMode] = useState<McpDisplayMode>("inline");
  const [bridge, setBridge] = useState<AppBridge | null>(null);
  const bridgeRef = useRef<AppBridge | null>(null);
  const { confirmLink, confirmationProps } = useLinkConfirmation();

  const sandboxUrl = useMemo(
    () => new URL("/mcp-sandbox-proxy.html", window.location.origin),
    [],
  );

  const hasCsp = data.csp !== undefined;
  const cspKey = useMemo(() => JSON.stringify(data.csp ?? null), [data.csp]);
  const stableCsp = useMemo((): SandboxConfig["csp"] => {
    if (!hasCsp) return undefined;
    return JSON.parse(cspKey) as SandboxConfig["csp"];
  }, [cspKey, hasCsp]);

  const sandbox = useMemo(
    () => ({ url: sandboxUrl, csp: stableCsp }),
    [sandboxUrl, stableCsp],
  );

  // Keep latest host callbacks in a ref so the bridge lifecycle stays single-mount
  // while always invoking fresh handlers and passing exhaustive-deps cleanly.
  const bridgeCallbacksRef = useRef({ host, confirmLink, displayModes });
  useEffect(() => {
    bridgeCallbacksRef.current = { host, confirmLink, displayModes };
  });

  useEffect(() => {
    const initialContext: McpUiHostContext = {
      platform: "web",
      theme: getTheme(),
      locale: navigator.language,
      timeZone: getBrowserTimezone(),
      displayMode: "inline",
      availableDisplayModes: bridgeCallbacksRef.current.displayModes,
    };

    const b = new AppBridge(null, HOST_INFO, HOST_CAPABILITIES, {
      hostContext: initialContext,
    });

    b.oncalltool = async (params) => {
      try {
        const result = await bridgeCallbacksRef.current.host.callTool(
          params.name,
          params.arguments,
        );
        const content = result.content.map((item) => {
          if (item && typeof item === "object") {
            const { annotations, ...rest } = item as Record<string, unknown>;
            return annotations == null ? rest : { ...rest, annotations };
          }
          return item;
        });
        return { content, isError: result.is_error ?? false } as Awaited<
          ReturnType<NonNullable<typeof b.oncalltool>>
        >;
      } catch (err) {
        const message = err instanceof Error ? err.message : "Tool call failed";
        return {
          content: [{ type: "text" as const, text: message }],
          isError: true,
        } as Awaited<ReturnType<NonNullable<typeof b.oncalltool>>>;
      }
    };

    b.onopenlink = async ({ url }) => {
      if (!(await bridgeCallbacksRef.current.confirmLink(url))) {
        return { isError: true };
      }
      await bridgeCallbacksRef.current.host.openLink(url);
      return {};
    };

    b.onmessage = async (params) => {
      const text = params.content
        .flatMap((c) =>
          c.type === "text" && "text" in c ? [String(c.text)] : [],
        )
        .join(" ")
        .trim();
      if (text) await bridgeCallbacksRef.current.host.sendMessage(text);
      return {};
    };

    b.onlistresources = async (params) => {
      try {
        const r = await bridgeCallbacksRef.current.host.listResources(
          params?.cursor as string | undefined,
        );
        return { resources: r.resources, nextCursor: r.next_cursor };
      } catch (err) {
        const message =
          err instanceof Error ? err.message : "Failed to list resources";
        throw Object.assign(new Error(message), { code: -32_603 });
      }
    };

    b.onlistresourcetemplates = async (params) => {
      try {
        const r = await bridgeCallbacksRef.current.host.listResourceTemplates(
          params?.cursor as string | undefined,
        );
        return {
          resourceTemplates: r.resource_templates,
          nextCursor: r.next_cursor,
        };
      } catch (err) {
        const message =
          err instanceof Error
            ? err.message
            : "Failed to list resource templates";
        throw Object.assign(new Error(message), { code: -32_603 });
      }
    };

    b.onreadresource = async (params, _extra) => {
      try {
        const r = await bridgeCallbacksRef.current.host.readResource(
          params.uri,
        );
        const contents = r.contents.flatMap(
          (
            item,
          ): (
            | { uri: string; text: string; mimeType?: string }
            | { uri: string; blob: string; mimeType?: string }
          )[] => {
            const base = { uri: item.uri, mimeType: item.mimeType };
            if (item.text !== undefined) return [{ ...base, text: item.text }];
            if (item.blob !== undefined) return [{ ...base, blob: item.blob }];
            return [];
          },
        );
        return { contents };
      } catch (err) {
        const message =
          err instanceof Error ? err.message : "Failed to read resource";
        throw Object.assign(new Error(message), { code: -32_603 });
      }
    };

    b.onlistprompts = async (params) => {
      try {
        const r = await bridgeCallbacksRef.current.host.listPrompts(
          params?.cursor as string | undefined,
        );
        return { prompts: r.prompts, nextCursor: r.next_cursor };
      } catch (err) {
        const message =
          err instanceof Error ? err.message : "Failed to list prompts";
        throw Object.assign(new Error(message), { code: -32_603 });
      }
    };

    b.onrequestdisplaymode = async ({ mode }) => {
      const modes = bridgeCallbacksRef.current.displayModes;
      const granted = (
        modes.includes(mode as McpDisplayMode) ? mode : "inline"
      ) as McpDisplayMode;
      setDisplayMode(granted);
      b.setHostContext({
        displayMode: granted,
        availableDisplayModes: modes,
      });
      return { mode: granted };
    };

    b.onloggingmessage = ({ level, data: logData }) => {
      if (["error", "critical", "alert", "emergency"].includes(level)) {
        console.error("[MCPApp]", logData);
      } else if (level === "warning") {
        console.warn("[MCPApp]", logData);
      } else {
        console.info("[MCPApp]", logData);
      }
    };

    b.fallbackRequestHandler = async (request) => {
      const err = new Error(`Method not supported by host: ${request.method}`);
      (err as unknown as { code: number }).code = -32_601;
      throw err;
    };

    bridgeRef.current = b;
    setBridge(b);

    return () => {
      // Protocol requires teardownResource before closing so the guest
      // can save state. We give it 500ms then force-close regardless.
      const timeout = setTimeout(() => b.close(), 500);
      b.teardownResource({})
        .catch(() => {
          /* best-effort teardown: force-close happens in finally regardless */
        })
        .finally(() => {
          clearTimeout(timeout);
          b.close();
        });
      bridgeRef.current = null;
    };
  }, []);

  // Escape to exit fullscreen
  const displayModeRef = useRef(displayMode);
  useEffect(() => {
    displayModeRef.current = displayMode;
  });

  useEffect(() => {
    const handleFullscreenEscape = (e: KeyboardEvent) => {
      if (e.key === "Escape" && displayModeRef.current === "fullscreen") {
        setDisplayMode("inline");
      }
    };
    window.addEventListener("keydown", handleFullscreenEscape);
    return () => window.removeEventListener("keydown", handleFullscreenEscape);
  }, []);

  // Observe the container and forward dimensions to the guest via hostContext
  const observeContainer = useCallback(
    (node: HTMLDivElement | null) => {
      if (!node || !bridge) return;
      const observer = new ResizeObserver((entries) => {
        const rect = entries[0]?.contentRect;
        if (!rect) return;
        bridgeRef.current?.setHostContext({
          containerDimensions: {
            width: Math.round(rect.width),
            height: Math.round(rect.height),
          },
        });
      });
      observer.observe(node);
      // Initial dimensions
      const rect = node.getBoundingClientRect();
      bridge.setHostContext({
        containerDimensions: {
          width: Math.round(rect.width),
          height: Math.round(rect.height),
        },
      });
      return () => observer.disconnect();
    },
    [bridge],
  );

  const toolInput = useMemo(
    () => data.tool_arguments ?? {},
    [data.tool_arguments],
  );

  const toolResult = useMemo(
    () => toCallToolResult(data.tool_result),
    [data.tool_result],
  );

  const handleSizeChanged = useCallback(
    (params: { width?: number; height?: number }) => {
      const h = Number(params.height);
      if (Number.isFinite(h) && h > 0) setAppHeight(Math.ceil(h));
    },
    [],
  );

  if (!bridge) return null;

  const frame = (
    <AppFrame
      html={data.html_content}
      sandbox={sandbox}
      appBridge={bridge}
      toolInput={toolInput}
      toolResult={toolResult}
      onSizeChanged={handleSizeChanged}
      onError={(e) => console.error("[MCPAppRenderer]", data.tool_name, e)}
    />
  );

  const linkDialog = <ConfirmationDialog {...confirmationProps} />;

  if (displayMode === "fullscreen") {
    return (
      <>
        <div
          ref={observeContainer}
          className="fixed inset-0 z-modal bg-background"
        >
          {frame}
        </div>
        {linkDialog}
      </>
    );
  }

  return (
    <>
      <div
        ref={observeContainer}
        className="rounded-2xl overflow-hidden border border-line-strong my-2 max-w-2xl"
        style={{ width: "100%", height: `${appHeight}px` }}
      >
        {frame}
      </div>
      {linkDialog}
    </>
  );
}
