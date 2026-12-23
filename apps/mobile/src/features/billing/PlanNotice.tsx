import { View } from "react-native";
import { Button } from "@/components/card-kit/button";
import { Text } from "@/components/card-kit/elements";
import { useOpenPlans } from "./useOpenPlans";
import { usePlan, usePlanActions } from "./usePlan";
import { useSellsPro } from "./usePlanOptions";

/** The line above the composer when a plan needs attention: no Pro, or a payment that failed. */
export function PlanNotice() {
  const { plan, status } = usePlan();
  const { run } = usePlanActions();
  const sellsPro = useSellsPro();
  const openPlans = useOpenPlans();
  if (!plan || !status) return null;
  const isPaying = status.plan_type === "pro";
  if (isPaying && !plan.problem) return null;

  const fix = plan.problem
    ? plan.actions.find(({ kind }) => kind === "apple")
    : undefined;
  const button = fix
    ? { label: fix.label, press: () => run(fix) }
    : !isPaying && sellsPro
      ? { label: "See plans", press: () => openPlans("mobile_paywall") }
      : null;
  return (
    <View
      testID="plan-notice"
      className="mb-2 flex-row flex-wrap items-center justify-end gap-x-3 gap-y-2 rounded-3xl bg-zinc-800 py-3 pr-3 pl-5"
    >
      <Text className="min-w-40 flex-1 text-base text-zinc-300">
        {plan.problem ?? "You'll need GAIA Pro to chat."}
      </Text>
      {button ? (
        <Button
          variant="secondary"
          size="md"
          shape="pill"
          onPress={button.press}
        >
          <Text>{button.label}</Text>
        </Button>
      ) : null}
    </View>
  );
}
