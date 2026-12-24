"use client";

import { ConnectedAppsList } from "@/features/connected-apps/components/ConnectedAppsList";
import { McpServerUrl } from "@/features/connected-apps/components/McpServerUrl";
import { SettingsPage } from "@/features/settings/components/ui/SettingsPage";

export default function ConnectedAppsSettings() {
  return (
    <SettingsPage>
      <div>
        <h2 className="text-lg font-semibold">Connected apps</h2>
        <p className="text-sm text-ink-muted">
          Apps like Claude, ChatGPT and Cursor that you let use your GAIA.
          Disconnect an app to cut its access right away.
        </p>
      </div>
      <McpServerUrl />
      <ConnectedAppsList />
    </SettingsPage>
  );
}
