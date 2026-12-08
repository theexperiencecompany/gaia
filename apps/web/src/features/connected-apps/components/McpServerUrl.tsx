"use client";

import CopyButton from "@/components/ui/CopyButton";
import { SettingsRow } from "@/features/settings/components/ui/SettingsRow";
import { SettingsSection } from "@/features/settings/components/ui/SettingsSection";
import { useDeployment } from "@/features/settings/hooks/useSetupStatus";
import { track } from "@/lib/analytics";

export function McpServerUrl() {
  const { mcp_server_url: url } = useDeployment();
  if (!url) return null;

  return (
    <SettingsSection>
      <SettingsRow
        label="GAIA's MCP server"
        description={
          <>
            Add GAIA as a connector in Claude, ChatGPT or Cursor with{" "}
            <span className="font-mono text-zinc-300">{url}</span>
          </>
        }
      >
        <CopyButton
          textToCopy={url}
          onCopied={() => track("connected_app:server_url_copied", {})}
        />
      </SettingsRow>
    </SettingsSection>
  );
}
