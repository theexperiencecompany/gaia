import { useInstalledSkills } from "@gaia/shared/settings";
import { View } from "react-native";
import { toast } from "sonner-native";
import { Text } from "@/components/card-kit/elements";
import { SettingsGroup } from "@/features/settings/components/SettingsGroup";
import { SettingsScreen } from "@/features/settings/components/SettingsScreen";
import {
  SettingsError,
  SettingsSkeleton,
} from "@/features/settings/components/SettingsStates";
import { SettingsSwitchRow } from "@/features/settings/components/SettingsSwitchRow";
import { skillsApi } from "@/features/settings/settings-api";

export default function SkillsRoute() {
  const { skills, loading, hasFailed, refetch, setEnabled } =
    useInstalledSkills(skillsApi, toast);

  const renderSkills = () => {
    if (loading) return <SettingsSkeleton />;
    if (hasFailed) return <SettingsError onRetry={() => void refetch()} />;
    if (skills.length === 0)
      return (
        <SettingsGroup>
          <View className="items-center gap-1 px-6 py-8">
            <Text className="font-medium">No skills yet</Text>
            <Text className="text-center text-sm text-ink-muted">
              Skills you add on the web show up here, ready to switch on or off.
            </Text>
          </View>
        </SettingsGroup>
      );
    return (
      <SettingsGroup>
        {skills.map((skill) => (
          <SettingsSwitchRow
            key={skill.id}
            label={skill.name}
            detail={skill.description}
            value={skill.enabled}
            onChange={(enabled) => void setEnabled(skill, enabled)}
          />
        ))}
      </SettingsGroup>
    );
  };

  return <SettingsScreen title="Skills">{renderSkills()}</SettingsScreen>;
}
