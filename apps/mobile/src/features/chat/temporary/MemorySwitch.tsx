import { SettingsGroup } from "@/features/settings/components/SettingsGroup";
import { SettingsSwitchRow } from "@/features/settings/components/SettingsSwitchRow";

interface MemorySwitchProps {
  isOn: boolean;
  onChange: (usesMemory: boolean) => void;
}

/** Whether the temporary chat about to start may use what GAIA knows about the person. */
export function MemorySwitch({ isOn, onChange }: MemorySwitchProps) {
  return (
    <SettingsGroup>
      <SettingsSwitchRow
        testID="temporary-memory-switch"
        label="Use my memories"
        value={isOn}
        onChange={onChange}
      />
    </SettingsGroup>
  );
}
