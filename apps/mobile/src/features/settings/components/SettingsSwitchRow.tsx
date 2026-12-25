import { Switch } from "react-native";
import { useColors } from "@/ui/theme";
import { SettingsRow, type SettingsRowProps } from "./SettingsRow";

interface SettingsSwitchRowProps
  extends Pick<
    SettingsRowProps,
    "label" | "detail" | "icon" | "testID" | "isDisabled"
  > {
  value: boolean;
  onChange: (value: boolean) => void;
}

export function SettingsSwitchRow({
  value,
  onChange,
  testID,
  ...row
}: SettingsSwitchRowProps) {
  const colors = useColors();
  return (
    <SettingsRow
      {...row}
      trailing={
        <Switch
          testID={testID}
          accessibilityLabel={row.label}
          value={value}
          disabled={row.isDisabled}
          onValueChange={onChange}
          trackColor={{ true: colors.accent, false: colors.control }}
          thumbColor={colors.onDark}
          // React Native pins the iOS switch to the top of its row.
          style={{ alignSelf: "center" }}
        />
      }
    />
  );
}
