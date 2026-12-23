import type { CheckoutSource, PlanDuration } from "@gaia/shared/api/generated";
import { useState } from "react";
import { Linking, View } from "react-native";
import { Button } from "@/components/card-kit/button";
import { Text } from "@/components/card-kit/elements";
import { Tick02Icon } from "@/components/icons";
import { SettingsGroup } from "@/features/settings/components/SettingsGroup";
import { SettingsRow } from "@/features/settings/components/SettingsRow";
import {
  SettingsError,
  SettingsSkeleton,
} from "@/features/settings/components/SettingsStates";
import { webUrl } from "@/lib/constants";
import { PurchaseProgress } from "./PurchaseProgress";
import { purchaseDesk } from "./purchases";
import { type PlanOption, usePlanOptions } from "./usePlanOptions";
import { useRestore } from "./useRestore";

const CYCLES: Record<PlanDuration, { label: string; period: string }> = {
  monthly: { label: "Monthly", period: "month" },
  yearly: { label: "Yearly", period: "year" },
};

const REASONS = {
  blocked:
    "Purchases are turned off on this iPhone. You can allow them in Screen Time.",
  store: "That payment didn't go through. You haven't been charged.",
  server: "We couldn't reach GAIA. You haven't been charged. Try again.",
} as const;

const visit = (path: string) => () => void Linking.openURL(webUrl(path));

interface PlanOfferProps {
  /** Where in the app this offer is, for the purchase funnel. */
  source: CheckoutSource;
  onDone: () => void;
}

/** The two ways to pay for Pro and everything that follows the tap; the offer sheet and onboarding both show it. */
export function PlanOffer({ source, onDone }: PlanOfferProps) {
  const phase = purchaseDesk.usePurchase((state) => state.phase);
  const { options, features, isError, retry } = usePlanOptions();
  const { restore, isRestoring } = useRestore();
  const [cycle, setCycle] = useState<PlanDuration>("monthly");

  if (
    phase.name !== "idle" &&
    phase.name !== "opening" &&
    phase.name !== "failed"
  )
    return <PurchaseProgress phase={phase} onDone={onDone} />;

  if (options.length === 0)
    return isError ? (
      <View className="gap-3">
        <Text className="text-zinc-400">
          We couldn't load the plans. Check your connection and try again.
        </Text>
        <SettingsError onRetry={retry} />
      </View>
    ) : (
      <SettingsSkeleton rows={3} />
    );

  const chosen =
    options.find((option) => option.cycle === cycle) ??
    (options[0] as PlanOption);
  const { period } = CYCLES[chosen.cycle];

  return (
    <View className="gap-5" testID="plan-offer">
      <View className="gap-2">
        {features.map((feature) => (
          <View key={feature} className="flex-row items-start gap-3">
            <Tick02Icon size={18} className="text-accent" />
            <Text className="flex-1 text-zinc-300">{feature}</Text>
          </View>
        ))}
      </View>

      <SettingsGroup>
        {options.map((option) => (
          <SettingsRow
            key={option.cycle}
            label={CYCLES[option.cycle].label}
            detail={[
              `${option.price} a ${CYCLES[option.cycle].period}`,
              option.monthly && `Works out to ${option.monthly} a month`,
            ]
              .filter(Boolean)
              .join("\n")}
            trailing={
              option.cycle === chosen.cycle ? (
                <Tick02Icon size={20} className="text-accent" />
              ) : null
            }
            onPress={() => setCycle(option.cycle)}
            testID={`plan-${option.cycle}`}
          />
        ))}
      </SettingsGroup>

      {phase.name === "failed" && (
        <Text className="text-sm text-warning">{REASONS[phase.reason]}</Text>
      )}

      <Button
        fullWidth
        className="h-14 rounded-2xl"
        isPending={phase.name === "opening"}
        onPress={() => void purchaseDesk.buy(chosen.cycle, source)}
      >
        <Text className="text-lg font-semibold">
          Subscribe for {chosen.price} a {period}
        </Text>
      </Button>
      <Text className="text-center text-sm text-zinc-400">
        Renews every {period} until you cancel. You can cancel any time in your
        Apple Account.
      </Text>

      <View className="flex-row justify-center gap-2">
        <Button
          variant="text"
          size="sm"
          isPending={isRestoring}
          onPress={restore}
        >
          <Text className="text-zinc-400">Restore purchases</Text>
        </Button>
        <Button variant="text" size="sm" onPress={visit("/terms")}>
          <Text className="text-zinc-400">Terms</Text>
        </Button>
        <Button variant="text" size="sm" onPress={visit("/privacy")}>
          <Text className="text-zinc-400">Privacy</Text>
        </Button>
      </View>
    </View>
  );
}
