import { View } from "react-native";
import { Text } from "@/components/card-kit/elements";
import { Spinner } from "@/components/card-kit/loading";
import { usePlan, usePlanActions } from "@/features/billing/usePlan";
import { SettingsGroup } from "@/features/settings/components/SettingsGroup";
import { SettingsRow } from "@/features/settings/components/SettingsRow";
import { SettingsScreen } from "@/features/settings/components/SettingsScreen";
import {
  SettingsError,
  SettingsSkeleton,
} from "@/features/settings/components/SettingsStates";

export default function PlanRoute() {
  const { plan, isError, refetch } = usePlan();
  const { run, isCancelling } = usePlanActions();

  const renderPlan = () => {
    if (!plan)
      return isError ? (
        <SettingsError onRetry={() => void refetch()} />
      ) : (
        <SettingsSkeleton rows={2} />
      );
    return (
      <>
        <SettingsGroup>
          <View className="gap-1 px-4 py-3" testID="plan-summary">
            <Text className="text-xl font-semibold">{plan.title}</Text>
            {plan.problem ? (
              <Text className="text-base text-warning">{plan.problem}</Text>
            ) : null}
            {plan.lines.map((line) => (
              <Text key={line} className="text-base text-zinc-400">
                {line}
              </Text>
            ))}
          </View>
        </SettingsGroup>
        {plan.actions.length > 0 && (
          <SettingsGroup>
            {plan.actions.map((action) => {
              const isBusy = action.kind === "cancel-web" && isCancelling;
              return (
                <SettingsRow
                  key={action.label}
                  label={action.label}
                  isDanger={action.kind === "cancel-web"}
                  isDisabled={isBusy}
                  trailing={isBusy ? <Spinner size="sm" /> : undefined}
                  onPress={() => run(action)}
                />
              );
            })}
          </SettingsGroup>
        )}
      </>
    );
  };

  return (
    <SettingsScreen title="Plan" testID="plan-screen">
      {renderPlan()}
    </SettingsScreen>
  );
}
