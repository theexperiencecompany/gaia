import { useState } from "react";
import { toast } from "sonner-native";
import { Text } from "@/components/card-kit/elements";
import {
  setThemePreference,
  type ThemePreference,
  useThemePreference,
} from "@/lib/theme-preference";
import { ChoiceSheet } from "./ChoiceSheet";
import { SettingsRow } from "./SettingsRow";

const CHOICES = [
  { value: "system", label: "System", hint: "Whichever this phone is set to" },
  { value: "light", label: "Light" },
  { value: "dark", label: "Dark" },
] as const satisfies readonly {
  value: ThemePreference;
  label: string;
  hint?: string;
}[];

/** Light, dark, or the phone's own setting. */
export function ThemeRow() {
  const preference = useThemePreference();
  const [isOpen, setIsOpen] = useState(false);
  return (
    <>
      <SettingsRow
        testID="theme-row"
        label="Theme"
        onPress={() => setIsOpen(true)}
        trailing={
          <Text className="text-ink-muted">
            {CHOICES.find(({ value }) => value === preference)?.label}
          </Text>
        }
      />
      <ChoiceSheet
        title="Theme"
        isOpen={isOpen}
        choices={CHOICES}
        selected={preference}
        onSelect={(value) =>
          void setThemePreference(value).catch(() =>
            toast.error("Couldn't save the theme on this phone"),
          )
        }
        onClose={() => setIsOpen(false)}
      />
    </>
  );
}
