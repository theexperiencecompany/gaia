import { type PlanAction, planFacts } from "@gaia/shared/settings";
import { View } from "react-native";
import { Text } from "@/components/card-kit/elements";
import { PlanFeatures } from "@/features/billing/PlanFeatures";
import { useOpenPlans } from "@/features/billing/useOpenPlans";
import { usePlan, usePlanActions } from "@/features/billing/usePlan";
import { useProFeatures, useSellsPro } from "@/features/billing/usePlanOptions";
import { useRestore } from "@/features/billing/useRestore";
import { ThinkingDots } from "@/features/chat/components/chat/ThinkingRow";
import { SettingsGroup } from "@/features/settings/components/SettingsGroup";
import { SettingsRow } from "@/features/settings/components/SettingsRow";
import { SettingsScreen } from "@/features/settings/components/SettingsScreen";
import {
  SettingsError,
  SettingsSkeleton,
} from "@/features/settings/components/SettingsStates";

/** Where the rest of the billing is looked after, for whoever the buttons lead to. */
function manageNote(actions: readonly PlanAction[]): string | undefined {
  return actions.some(({ kind }) => kind === "apple")
    ? "Your payment method and receipts are in your Apple Account."
    : undefined;
}

export default function PlanRoute() {
  const { plan, status, isError, error, refetch } = usePlan();
  const sellsPro = useSellsPro();
  const soldFeatures = useProFeatures();
  const openPlans = useOpenPlans();
  const { restore, isRestoring } = useRestore();
  const { run, isCancelling } = usePlanActions();

  const renderPlan = () => {
    if (!plan)
      return isError ? (
        <SettingsError error={error} onRetry={() => void refetch()} />
      ) : (
        <SettingsSkeleton rows={6} />
      );
    const facts = status ? planFacts(status) : [];
    const features = status?.current_plan?.features ?? soldFeatures;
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
        {facts.length > 0 && (
          <SettingsGroup title="Billing">
            {facts.map(({ label, value, detail }) => (
              <SettingsRow
                key={label}
                label={label}
                detail={detail}
                trailing={<Text className="text-ink-muted">{value}</Text>}
              />
            ))}
          </SettingsGroup>
        )}
        {plan.actions.length > 0 && (
          <SettingsGroup footer={manageNote(plan.actions)}>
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
        {features.length > 0 && (
          <SettingsGroup title="What Pro includes">
            <View className="px-4 py-3">
              <PlanFeatures features={features} />
            </View>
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
