"use client";

import { LinkMobileQr } from "@/features/mobile-connect/LinkMobileQr";
import { SettingsPage } from "@/features/settings/components/ui/SettingsPage";
import { SettingsRow } from "@/features/settings/components/ui/SettingsRow";
import { SettingsSection } from "@/features/settings/components/ui/SettingsSection";

export default function MobileSettings() {
  return (
    <SettingsPage>
      <SettingsSection title="Link mobile">
        <SettingsRow
          label="Sign in on your phone"
          description="Scan the QR with your iPhone Camera, then tap Open in Gaia."
        />
        <div className="flex justify-center px-4 py-6">
          <LinkMobileQr />
        </div>
      </SettingsSection>
    </SettingsPage>
  );
}
