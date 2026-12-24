import { View } from "react-native";
import { Button } from "@/components/card-kit/button";
import { Text } from "@/components/card-kit/elements";
import { usePlan, usePlanActions } from "./usePlan";

/** The line above the composer when a plan needs attention: no Pro, or a payment that failed. */
export function PlanNotice() {
  const { plan, status } = usePlan();
  const { run } = usePlanActions();
  if (!plan || !status) return null;
  const isPaying = status.plan_type === "pro";
  if (isPaying && !plan.problem) return null;

  const fix = plan.problem
    ? plan.actions.find(({ kind }) => kind === "apple")
    : undefined;
  return (
    <View
      testID="plan-notice"
      className="mb-2 flex-row items-center gap-3 rounded-2xl bg-zinc-800/80 px-4 py-2.5"
    >
      <Text className="flex-1 text-sm text-zinc-400">
        {plan.problem ?? "You'll need GAIA Pro to chat."}
      </Text>
      {fix ? (
        <Button
          variant="secondary"
          size="sm"
          shape="pill"
          onPress={() => run(fix)}
        >
          <Text>{fix.label}</Text>
        </Button>
      ) : null}
    </View>
  );
}
