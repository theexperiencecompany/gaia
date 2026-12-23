import {
  MutationCache,
  QueryClient,
  QueryClientProvider,
} from "@tanstack/react-query";
import { Redirect, useLocalSearchParams, useRouter } from "expo-router";
import { useEffect, useState } from "react";
import { ScrollView, View } from "react-native";
import PlansRoute from "@/app/plans";
import PlanRoute from "@/app/settings/plan";
import { SafeAreaView } from "@/components/safe-area-view";
import {
  PLAN_STATES,
  type PlanState,
  PREVIEW_PLANS,
  PREVIEW_PRODUCTS,
} from "@/features/billing/dev/states";
import { PlanNotice } from "@/features/billing/PlanNotice";
import { purchaseDesk } from "@/features/billing/purchases";
import {
  storePlansKey,
  storeProductsKey,
} from "@/features/billing/usePlanOptions";
import { SettingsGroup } from "@/features/settings/components/SettingsGroup";
import { SettingsRow } from "@/features/settings/components/SettingsRow";
import { subscriptionStatusQuery } from "@/features/settings/settings-api";

const STATES: Record<string, PlanState> = PLAN_STATES;
const SCREENS = { offer: PlansRoute, plan: PlanRoute, notice: PlanNotice };

/** A query client that already holds every answer the screen asks for, so nothing is fetched. */
function answering({ status, sells = "products" }: PlanState): QueryClient {
  const client = new QueryClient({
    // The person looking is really signed in: a made-up plan's button must not change theirs.
    mutationCache: new MutationCache({
      onMutate: () => {
        throw new Error("nothing is changed from a preview");
      },
    }),
    defaultOptions: {
      queries: {
        staleTime: Number.POSITIVE_INFINITY,
        retry: false,
        retryOnMount: false,
      },
    },
  });
  client.setQueryData(subscriptionStatusQuery.queryKey, status);
  const isSelfHosted = status.plan_type === "pro" && !status.subscription;
  client.setQueryData(storePlansKey(), isSelfHosted ? [] : PREVIEW_PLANS);
  const products = storeProductsKey(PREVIEW_PLANS.map(({ id }) => id));
  if (sells === "products") client.setQueryData(products, PREVIEW_PRODUCTS);
  else
    void client.prefetchQuery({
      queryKey: products,
      queryFn: () =>
        sells === "loading"
          ? new Promise<never>(() => undefined)
          : Promise.reject(new Error("the store does not sell every plan")),
    });
  return client;
}

function Preview({ state }: { state: PlanState }) {
  const [client] = useState(() => answering(state));
  const { phase = { name: "idle" } } = state;
  useEffect(() => {
    purchaseDesk.usePurchase.setState({ phase });
    return purchaseDesk.reset;
  }, [phase]);
  const Screen = SCREENS[state.screen];
  return (
    <QueryClientProvider client={client}>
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
