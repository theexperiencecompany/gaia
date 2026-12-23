import type { CheckoutSource } from "@gaia/shared/api/generated";
import { useLocalSearchParams, useRouter } from "expo-router";
import { ScrollView, View } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";
import { Text } from "@/components/card-kit/elements";
import { PlanOffer } from "@/features/billing/PlanOffer";
import { usePlan } from "@/features/billing/usePlan";

/** The offer, over whatever asked for it. */
export default function PlansRoute() {
  const router = useRouter();
  const insets = useSafeAreaInsets();
  const { source } = useLocalSearchParams<{ source: CheckoutSource }>();
  const { status } = usePlan();
  const isBack = Boolean(status?.has_ever_subscribed);

  return (
    <ScrollView
      testID="plans-screen"
      className="flex-1 bg-[#111111]"
      contentContainerStyle={{
        padding: 24,
        paddingBottom: insets.bottom + 24,
        gap: 20,
      }}
    >
      <View className="gap-1">
        <Text className="text-3xl font-semibold">
          {isBack ? "Welcome back" : "GAIA Pro"}
        </Text>
        <Text className="text-zinc-400">
          {isBack
            ? "Pick up right where you left off."
            : "Everything GAIA does, in one plan."}
        </Text>
      </View>
      <PlanOffer source={source} onDone={() => router.back()} />
    </ScrollView>
  );
}
