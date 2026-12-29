"use client";

import type React from "react";
import type { ModalAction } from "@/features/settings/components/SettingsMenu";
import { clientLazy } from "@/lib/clientLazy";
import type { SettingsSection } from "./sectionKeys";

type SetModalAction = React.Dispatch<React.SetStateAction<ModalAction | null>>;

// Lazy-load each settings panel via `clientLazy` so visiting one tab only
// loads and compiles that section instead of all 23.
const AccountSettings = clientLazy(
  () => import("@/features/settings/components/AccountSettings"),
);
const BriefingsSettings = clientLazy(() =>
  import("@/features/settings/components/BriefingsSettings").then((m) => ({
    default: m.BriefingsSettings,
  })),
);
const BrowserSettings = clientLazy(
  () => import("@/features/settings/components/BrowserSettings"),
);
const ComposioSetupSettings = clientLazy(() =>
  import("@/features/settings/components/ComposioSetupSettings").then((m) => ({
    default: m.ComposioSetupSettings,
  })),
);
const ConnectedAppsSettings = clientLazy(
  () => import("@/features/settings/components/ConnectedAppsSettings"),
);
const DesktopSettings = clientLazy(
  () => import("@/features/settings/components/DesktopSettings"),
);
const DevicesSettings = clientLazy(
  () => import("@/features/settings/components/DevicesSettings"),
);
const ExperimentalFeaturesSettings = clientLazy(
  () => import("@/features/settings/components/ExperimentalFeaturesSettings"),
);
const IntegrationInstructionsSettings = clientLazy(() =>
  import("@/features/settings/components/IntegrationInstructionsSettings").then(
    (m) => ({ default: m.IntegrationInstructionsSettings }),
  ),
);
const LinkedAccountsSettings = clientLazy(
  () => import("@/features/settings/components/LinkedAccountsSettings"),
);
const MascotSettings = clientLazy(() =>
  import("@/features/settings/components/MascotSettings").then((m) => ({
    default: m.MascotSettings,
  })),
);
const MembersSettings = clientLazy(() =>
  import("@/features/settings/components/MembersSettings").then((m) => ({
    default: m.MembersSettings,
  })),
);
const MemorySettings = clientLazy(
  () => import("@/features/settings/components/MemorySettings"),
);
const MobileSettings = clientLazy(
  () => import("@/features/settings/components/MobileSettings"),
);
const NotificationSettings = clientLazy(
  () => import("@/features/settings/components/NotificationSettings"),
);
const PostmarksSettings = clientLazy(() =>
  import("@/features/settings/components/PostmarksSettings").then((m) => ({
    default: m.PostmarksSettings,
  })),
);
const PreferencesSettings = clientLazy(
  () => import("@/features/settings/components/PreferencesSettings"),
);
const ProfileCardSettings = clientLazy(
  () => import("@/features/settings/components/ProfileCardSettings"),
);
const ProvidersSettings = clientLazy(() =>
  import("@/features/settings/components/ProvidersSettings").then((m) => ({
    default: m.ProvidersSettings,
  })),
);
const SkillsSettings = clientLazy(
  () => import("@/features/settings/components/SkillsSettings"),
);
const SubscriptionSettings = clientLazy(() =>
  import("@/features/settings/components/SubscriptionSettings").then((m) => ({
    default: m.SubscriptionSettings,
  })),
);
const UsageSettings = clientLazy(
  () => import("@/features/settings/components/UsageSettings"),
);
const VoiceSettings = clientLazy(
  () => import("@/features/settings/components/VoiceSettings"),
);

interface SectionComponentProps {
  readonly section: SettingsSection;
  readonly setModalAction: SetModalAction;
}

// One panel per section; the two that confirm through a modal get its setter.
const SECTION_PANELS: Record<
  SettingsSection,
  (setModalAction: SetModalAction) => React.ReactNode
> = {
  account: (setModalAction) => (
    <AccountSettings setModalAction={setModalAction} />
  ),
  gaia: () => <MascotSettings />,
  profile: () => <ProfileCardSettings />,
  "linked-accounts": () => <LinkedAccountsSettings />,
  mobile: () => <MobileSettings />,
  providers: () => <ProvidersSettings />,
  "integrations-setup": () => <ComposioSetupSettings />,
  members: () => <MembersSettings />,
  subscription: () => <SubscriptionSettings />,
  usage: () => <UsageSettings />,
  preferences: (setModalAction) => (
    <PreferencesSettings setModalAction={setModalAction} />
  ),
  voice: () => <VoiceSettings />,
  instructions: () => <IntegrationInstructionsSettings />,
  memory: () => <MemorySettings />,
  skills: () => <SkillsSettings />,
  notifications: () => <NotificationSettings />,
  briefings: () => <BriefingsSettings />,
  postmarks: () => <PostmarksSettings />,
  devices: () => <DevicesSettings />,
  "connected-apps": () => <ConnectedAppsSettings />,
  browser: () => <BrowserSettings />,
  experimental: () => <ExperimentalFeaturesSettings />,
  desktop: () => <DesktopSettings />,
};

export function SectionComponent({
  section,
  setModalAction,
}: SectionComponentProps) {
  return SECTION_PANELS[section](setModalAction);
}
