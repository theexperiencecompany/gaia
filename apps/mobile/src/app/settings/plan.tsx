import { View } from "react-native";
import { Text } from "@/components/card-kit/elements";
import { useOpenPlans } from "@/features/billing/useOpenPlans";
import { usePlan, usePlanActions } from "@/features/billing/usePlan";
import { useSellsPro } from "@/features/billing/usePlanOptions";
import { useRestore } from "@/features/billing/useRestore";
import { ThinkingDots } from "@/features/chat/components/chat/ThinkingRow";
import { SettingsGroup } from "@/features/settings/components/SettingsGroup";
import { SettingsRow } from "@/features/settings/components/SettingsRow";
import { SettingsScreen } from "@/features/settings/components/SettingsScreen";
import {
  SettingsError,
  SettingsSkeleton,
} from "@/features/settings/components/SettingsStates";

export default function PlanRoute() {
  const { plan, status, isError, refetch } = usePlan();
  const sellsPro = useSellsPro();
  const openPlans = useOpenPlans();
  const { restore, isRestoring } = useRestore();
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
          <View className="gap-1.5 px-5 py-5" testID="plan-summary">
            <Text className="text-2xl font-semibold">{plan.title}</Text>
            {plan.problem ? (
              <Text className="text-base text-warning">{plan.problem}</Text>
            ) : null}
            {plan.lines.map((line) => (
              <Text key={line} className="text-base text-ink-muted">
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
                  trailing={isBusy ? <ThinkingDots /> : undefined}
                  onPress={() => run(action)}
                />
              );
            })}
          </SettingsGroup>
        )}
        {sellsPro && (
          <SettingsGroup>
            {status?.plan_type !== "pro" && plan.actions.length === 0 && (
              <SettingsRow
                label="See plans"
                pushes
                onPress={() => openPlans("mobile_settings")}
              />
            )}
            <SettingsRow
              label="Restore purchases"
              isDisabled={isRestoring}
              trailing={isRestoring ? <ThinkingDots /> : undefined}
              onPress={restore}
            />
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
