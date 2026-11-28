import { redirect } from "next/navigation";
import { EffectSettingsAccountBranch } from "@/components/effect/EffectSettingsAccountBranch";
import { EffectSettingsPreferencesBranch } from "@/components/effect/EffectSettingsPreferencesBranch";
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

export default async function SettingsSectionPage({
  params,
  searchParams,
}: PageProps) {
  const { section } = await params;
  const { effect } = await searchParams;

  if (!isValidSection(section)) {
    redirect(`/settings/${DEFAULT_SECTION}`);
  }

  // The Account and Preferences sections are ported to Effect UI;
  // `?effect=1` swaps them in.
  if (effect === "1" && section === "account" && EFFECT_UI_ENABLED) {
    return <EffectSettingsAccountBranch apiBaseUrl={API_BASE_URL} />;
  }

  if (effect === "1" && section === "preferences" && EFFECT_UI_ENABLED) {
    return <EffectSettingsPreferencesBranch apiBaseUrl={API_BASE_URL} />;
  }

  return <SettingsSectionClient section={section as SettingsSection} />;
}
