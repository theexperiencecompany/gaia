import type { OnboardingPreferences } from "@gaia/shared/api/generated";
import {
  PROFESSIONS,
  RESPONSE_STYLES,
} from "@gaia/shared/constants/preferences";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useRouter } from "expo-router";
import { useState } from "react";
import { toast } from "sonner-native";
import { Text } from "@/components/card-kit/elements";
import { BrainIcon, PencilEdit02Icon, ZapIcon } from "@/components/icons";
import { ChoiceSheet } from "@/features/settings/components/ChoiceSheet";
import { SettingsGroup } from "@/features/settings/components/SettingsGroup";
import { SettingsRow } from "@/features/settings/components/SettingsRow";
import { SettingsScreen } from "@/features/settings/components/SettingsScreen";
import { accountQuery, profileApi } from "@/features/settings/settings-api";

const ICON = { size: 22, className: "text-ink-body" } as const;

const labelOf = (
  options: readonly { value: string; label: string }[],
  value: string | null | undefined,
) => options.find((option) => option.value === value)?.label;

/** The user's saved preferences, changed on screen at once and put back if the save fails. */
function usePreferences() {
  const cache = useQueryClient();
  const { data: account } = useQuery(accountQuery);
  const { mutate } = useMutation({
    mutationFn: profileApi.updatePreferences,
    onError: () => toast.error("Couldn't save that"),
    onSettled: () =>
      cache.invalidateQueries({ queryKey: accountQuery.queryKey }),
  });
  const preferences = account?.onboarding.preferences;
  const update = (change: OnboardingPreferences) => {
    if (!account) return;
    cache.setQueryData(accountQuery.queryKey, {
      ...account,
      onboarding: {
        ...account.onboarding,
        preferences: { ...preferences, ...change },
      },
    });
    mutate({
      profession: preferences?.profession,
      response_style: preferences?.response_style,
      ...change,
    });
  };
  return { preferences, update };
}

export default function PersonalizeRoute() {
  const router = useRouter();
  const { preferences, update } = usePreferences();
  const [choosing, setChoosing] = useState<"profession" | "style" | null>(null);
  const style = preferences?.response_style;

  return (
    <SettingsScreen title="Personalize">
      <SettingsGroup footer="GAIA uses these to decide what matters to you and how to say it.">
        <SettingsRow
          label="Profession"
          trailing={
            <Text className="text-ink-muted">
              {labelOf(PROFESSIONS, preferences?.profession) ?? "Not set"}
            </Text>
          }
          pushes
          onPress={() => setChoosing("profession")}
        />
        <SettingsRow
          label="Reply style"
          trailing={
            <Text className="text-ink-muted">
              {labelOf(RESPONSE_STYLES, style) ??
                (style ? "Your own" : "Not set")}
            </Text>
          }
          pushes
          onPress={() => setChoosing("style")}
        />
      </SettingsGroup>
      <SettingsGroup>
        <SettingsRow
          label="Custom instructions"
          detail="What GAIA should always do"
          icon={<PencilEdit02Icon {...ICON} />}
          pushes
          onPress={() => router.push("/settings/instructions")}
        />
        <SettingsRow
          label="Memories"
          detail="What GAIA remembers about you"
          icon={<BrainIcon {...ICON} />}
          pushes
          onPress={() => router.push("/settings/memories")}
        />
        <SettingsRow
          label="Skills"
          detail="Extra know-how you've added"
          icon={<ZapIcon {...ICON} />}
          pushes
          onPress={() => router.push("/settings/skills")}
        />
      </SettingsGroup>
      <ChoiceSheet
        title="Profession"
        isOpen={choosing === "profession"}
        choices={PROFESSIONS}
        selected={
          PROFESSIONS.find(({ value }) => value === preferences?.profession)
            ?.value
        }
        onSelect={(profession) => update({ profession })}
        onClose={() => setChoosing(null)}
      />
      <ChoiceSheet
        title="Reply style"
        isOpen={choosing === "style"}
        choices={RESPONSE_STYLES}
        selected={RESPONSE_STYLES.find(({ value }) => value === style)?.value}
        onSelect={(response_style) => update({ response_style })}
        onClose={() => setChoosing(null)}
      />
    </SettingsScreen>
  );
}
