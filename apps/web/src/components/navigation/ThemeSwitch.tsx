"use client";

import { ComputerIcon, Moon02Icon, Sun03Icon } from "@icons";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { track } from "@/lib/analytics";
import {
  setThemePreference,
  type ThemePreference,
  useThemePreference,
} from "@/lib/theme/theme";

const CHOICES: readonly {
  theme: ThemePreference;
  label: string;
  icon: typeof Sun03Icon;
}[] = [
  { theme: "light", label: "Light", icon: Sun03Icon },
  { theme: "dark", label: "Dark", icon: Moon02Icon },
  { theme: "system", label: "Same as this device", icon: ComputerIcon },
];

/** Light, dark, or whatever the device is set to. */
export function ThemeSwitch() {
  const chosen = useThemePreference();
  return (
    <fieldset className="flex items-center rounded-full bg-glass p-0.5">
      <legend className="sr-only">Theme</legend>
      {CHOICES.map(({ theme, label, icon: Icon }) => (
        <GaiaButton
          key={theme}
          isIconOnly
          size="sm"
          variant={theme === chosen ? "default-soft" : "ghost"}
          tone={theme === chosen ? "ink" : "faint"}
          aria-label={label}
          aria-pressed={theme === chosen}
          className="size-7 min-w-7"
          onPress={() => {
            if (theme === chosen) return;
            setThemePreference(theme);
            track("settings:theme_changed", { theme });
          }}
        >
          <Icon className="size-4" />
        </GaiaButton>
      ))}
    </fieldset>
  );
}
