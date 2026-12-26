"use client";

import { Chip, ListBox, Select } from "@heroui/react";
import { inputVariants } from "@/components/shared/controlVariants";
import { GaiaListBoxItem } from "@/components/shared/GaiaListBoxItem";
import { GaiaSelectValue } from "@/components/shared/GaiaSelectValue";
import { SettingsRow } from "@/features/settings/components/ui/SettingsRow";
import { SettingsSection } from "@/features/settings/components/ui/SettingsSection";
import { track } from "@/lib/analytics";
import {
  setThemePreference,
  type ThemePreference,
  useThemePreference,
} from "@/lib/theme/theme";

const THEMES: { key: ThemePreference; label: string; description: string }[] = [
  {
    key: "system",
    label: "System",
    description: "Light or dark, whichever this device is set to.",
  },
  {
    key: "light",
    label: "Light",
    description: "Always light on this device.",
  },
  { key: "dark", label: "Dark", description: "Always dark on this device." },
];

export function AppearanceSettings() {
  const preference = useThemePreference();

  return (
    <SettingsSection
      title="Appearance"
      titleAccessory={
        <Chip size="sm" variant="soft" color="success">
          Beta
        </Chip>
      }
    >
      <SettingsRow
        label="Theme"
        description={THEMES.find((t) => t.key === preference)?.description}
      >
        <Select
          className={inputVariants({ size: "sm", className: "w-48" })}
          aria-label="Theme"
          value={preference}
          onChange={(key) => {
            const next = THEMES.find((t) => t.key === key)?.key;
            if (!next || next === preference) return;
            setThemePreference(next);
            track("settings:theme_changed", { theme: next });
          }}
        >
          <Select.Trigger>
            <GaiaSelectValue />
            <Select.Indicator />
          </Select.Trigger>
          <Select.Popover>
            <ListBox>
              {THEMES.map((t) => (
                <GaiaListBoxItem key={t.key} id={t.key} textValue={t.label} />
              ))}
            </ListBox>
          </Select.Popover>
        </Select>
      </SettingsRow>
    </SettingsSection>
  );
}
