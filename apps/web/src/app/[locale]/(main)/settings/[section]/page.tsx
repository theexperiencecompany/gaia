import { redirect } from "next/navigation";
import type { ReactElement } from "react";
import { EffectSettingsAccountBranch } from "@/components/effect/EffectSettingsAccountBranch";
import { EffectSettingsExperimentalBranch } from "@/components/effect/EffectSettingsExperimentalBranch";
import { EffectSettingsLinkedAccountsBranch } from "@/components/effect/EffectSettingsLinkedAccountsBranch";
import { EffectSettingsMembersBranch } from "@/components/effect/EffectSettingsMembersBranch";
import { EffectSettingsPreferencesBranch } from "@/components/effect/EffectSettingsPreferencesBranch";
import { EffectSettingsUsageBranch } from "@/components/effect/EffectSettingsUsageBranch";
import { EffectSettingsVoiceBranch } from "@/components/effect/EffectSettingsVoiceBranch";
import { EFFECT_UI_ENABLED } from "@/config/effectUi";
import type { SettingsSection } from "@/features/settings/config/sectionKeys";
import {
  DEFAULT_SECTION,
  isValidSection,
} from "@/features/settings/config/sectionKeys";
import SettingsSectionClient from "./SettingsSectionClient";

interface PageProps {
  params: Promise<{ readonly section: string }>;
  searchParams: Promise<{ readonly effect?: string }>;
}

const API_BASE_URL = process.env.NEXT_PUBLIC_API_BASE_URL ?? "/api/v1/";

/** The sections ported to Effect UI; every other section stays React. */
const EFFECT_BRANCHES: Partial<
  Record<SettingsSection, (apiBaseUrl: string) => ReactElement>
> = {
  account: (apiBaseUrl) => (
    <EffectSettingsAccountBranch apiBaseUrl={apiBaseUrl} />
  ),
  preferences: (apiBaseUrl) => (
    <EffectSettingsPreferencesBranch apiBaseUrl={apiBaseUrl} />
  ),
  usage: (apiBaseUrl) => <EffectSettingsUsageBranch apiBaseUrl={apiBaseUrl} />,
  "linked-accounts": (apiBaseUrl) => (
    <EffectSettingsLinkedAccountsBranch apiBaseUrl={apiBaseUrl} />
  ),
  members: (apiBaseUrl) => (
    <EffectSettingsMembersBranch apiBaseUrl={apiBaseUrl} />
  ),
  voice: (apiBaseUrl) => <EffectSettingsVoiceBranch apiBaseUrl={apiBaseUrl} />,
  experimental: (apiBaseUrl) => (
    <EffectSettingsExperimentalBranch apiBaseUrl={apiBaseUrl} />
  ),
};

export default async function SettingsSectionPage({
  params,
  searchParams,
}: PageProps) {
  const { section } = await params;
  const { effect } = await searchParams;

  if (!isValidSection(section)) {
    redirect(`/settings/${DEFAULT_SECTION}`);
  }

  // Each ported section gets `?effect=1`; the React branch stays live for the
  // sections that are not ported yet.
  const branch = EFFECT_BRANCHES[section];
  if (effect === "1" && branch !== undefined && EFFECT_UI_ENABLED) {
    return branch(API_BASE_URL);
  }

  return <SettingsSectionClient section={section as SettingsSection} />;
}
