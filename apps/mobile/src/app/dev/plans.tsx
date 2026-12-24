import { QueryClientProvider } from "@tanstack/react-query";
import { Redirect, useLocalSearchParams, useRouter } from "expo-router";
import { useState } from "react";
import { ScrollView, View } from "react-native";
import PlanRoute from "@/app/settings/plan";
import { SafeAreaView } from "@/components/safe-area-view";
import { answering } from "@/features/billing/dev/preview-client";
import { previewDesk } from "@/features/billing/dev/preview-desk";
import { PLAN_STATES, type PlanState } from "@/features/billing/dev/states";
import { PlanNotice } from "@/features/billing/PlanNotice";
import { PlanOffer } from "@/features/billing/PlanOffer";
import { PurchaseDeskContext } from "@/features/billing/purchase-desk";
import { SettingsGroup } from "@/features/settings/components/SettingsGroup";
import { SettingsRow } from "@/features/settings/components/SettingsRow";

const STATES: Record<string, PlanState> = PLAN_STATES;
function Offer() {
  const router = useRouter();
  return <PlanOffer source="mobile_settings" onClose={router.back} />;
}

const SCREENS = { offer: Offer, plan: PlanRoute, notice: PlanNotice };

function Preview({ state }: { state: PlanState }) {
  const [client] = useState(() => answering(state));
  const [desk] = useState(() => previewDesk(state.phase ?? { name: "idle" }));
  const Screen = SCREENS[state.screen];
  return (
    <QueryClientProvider client={client}>
      <PurchaseDeskContext value={desk}>
        <View
          className="flex-1 bg-[#111111]"
          style={
            state.screen === "notice"
              ? { justifyContent: "flex-end", padding: 16, paddingBottom: 48 }
              : undefined
          }
        >
          <Screen />
        </View>
      </PurchaseDeskContext>
    </QueryClientProvider>
  );
}

/** Every state of the plan screens on made-up answers. `?state=` opens one; without it, a list of them. */
export default function PlanStates() {
  const router = useRouter();
  const { state } = useLocalSearchParams<{ state?: string }>();
  if (!__DEV__) return <Redirect href="/" />;
  const chosen = state ? STATES[state] : undefined;
  if (chosen) return <Preview key={state} state={chosen} />;
  return (
    <SafeAreaView className="flex-1 bg-[#111111]">
      <ScrollView contentContainerStyle={{ padding: 16 }}>
        <SettingsGroup>
          {Object.entries(STATES).map(([name, { label }]) => (
            <SettingsRow
              key={name}
              label={label}
              pushes
              onPress={() => router.push(`/dev/plans?state=${name}`)}
            />
          ))}
        </SettingsGroup>
      </ScrollView>
    </SafeAreaView>
  );
}
