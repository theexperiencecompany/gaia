import {
  PROFESSIONS,
  RESPONSE_STYLES,
} from "@gaia/shared/constants/preferences";
import { type ReactNode, useState } from "react";
import { Text } from "@/components/card-kit/elements";
import { Skeleton } from "@/components/card-kit/loading";
import { usePreferences } from "../hooks/usePreferences";
import { ChoiceSheet } from "./ChoiceSheet";
import { SettingsRow } from "./SettingsRow";

const PREFERENCES = {
  profession: { label: "Profession", choices: PROFESSIONS },
  response_style: { label: "Reply style", choices: RESPONSE_STYLES },
} as const;

interface PreferenceRowProps {
  preference: keyof typeof PREFERENCES;
  icon: ReactNode;
}

/** One thing GAIA goes by about them, picked from a list without leaving the page. */
export function PreferenceRow({ preference, icon }: PreferenceRowProps) {
  const [isChoosing, setIsChoosing] = useState(false);
  const { isKnown, preferences, isError, refetch, update } = usePreferences();
  const { label, choices } = PREFERENCES[preference];
  const value = preferences?.[preference];
  const chosen = choices.find((choice) => choice.value === value);
  const hasFailed = isError && !isKnown;

  const press = () => {
    if (isKnown) setIsChoosing(true);
    else void refetch();
  };
  const renderValue = () => {
    if (hasFailed) return null;
    if (!isKnown) return <Skeleton className="h-4 w-20 rounded-full" />;
    return (
      <Text className="text-ink-muted">
        {chosen?.label ?? (value ? "Your own" : "Not set")}
      </Text>
    );
  };

  return (
    <>
      <SettingsRow
        testID={`settings-${preference}`}
        label={label}
        icon={icon}
        detail={hasFailed ? "Couldn't load. Tap to try again." : undefined}
        trailing={renderValue()}
        pushes={isKnown}
        onPress={isKnown || hasFailed ? press : undefined}
      />
      <ChoiceSheet
        title={label}
        isOpen={isChoosing}
        choices={choices}
        selected={chosen?.value}
        onSelect={(picked) => update({ [preference]: picked })}
        onClose={() => setIsChoosing(false)}
      />
    </>
  );
}
