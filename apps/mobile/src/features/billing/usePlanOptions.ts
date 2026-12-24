import type { PlanDuration, PlanResponse } from "@gaia/shared/api/generated";
import { currencyExponent, formatMoney } from "@gaia/shared/utils";
import { useQuery } from "@tanstack/react-query";
import { api, getApiOrigin } from "@/lib/api";
import { useSessionStore } from "@/lib/session";
import { HAS_STORE, readProducts, type StoreProduct } from "./store";

const MONTHS_A_YEAR = 12;

export const CYCLES: Record<PlanDuration, { label: string; period: string }> = {
  monthly: { label: "Monthly", period: "month" },
  yearly: { label: "Yearly", period: "year" },
};

/** Where the server's plans and the store's prices for them are kept. */
export const storePlansKey = () => ["plans", getApiOrigin()];
export const storeProductsKey = (ids: string[]) => ["store", "products", ids];

/** One way to pay for Pro, priced by the store. */
export interface PlanOption {
  cycle: PlanDuration;
  /** The amount charged each period: "$33.99". */
  price: string;
  /** What a yearly plan comes to a month: "$28.33". */
  monthly: string | null;
  /** How much less than twelve monthly payments, in whole percent; null when it is none. */
  saving: number | null;
}

function monthlyShare({ price, currency }: StoreProduct): string | null {
  if (price === null) return null;
  const minorUnits = 10 ** currencyExponent(currency);
  return formatMoney(
    Math.round((price / MONTHS_A_YEAR) * minorUnits),
    currency,
  );
}

function savingOver(
  monthly: StoreProduct,
  yearly: StoreProduct,
): number | null {
  if (!monthly.price || yearly.price === null) return null;
  const percent = Math.round(
    (1 - yearly.price / (monthly.price * MONTHS_A_YEAR)) * 100,
  );
  return percent > 0 ? percent : null;
}

/** The plans this server sells in the App Store; none on a self-hosted server or on Android. */
function useSoldPlans() {
  const isSignedIn = useSessionStore(({ status }) => status === "signedIn");
  return useQuery({
    queryKey: storePlansKey(),
    queryFn: () => api.get<PlanResponse[]>("/payments/plans"),
    enabled: HAS_STORE && isSignedIn,
    staleTime: Number.POSITIVE_INFINITY,
    select: (plans) => plans.filter((plan) => plan.apple_product_id),
  });
}

export function useSellsPro(): boolean {
  return Boolean(useSoldPlans().data?.length);
}

const NO_FEATURES: string[] = [];

/** What Pro includes, in the server's words; empty where the app sells nothing. */
export function useProFeatures(): string[] {
  return useSoldPlans().data?.[0]?.features ?? NO_FEATURES;
}

/** Whether plans can be bought here; not on a self-hosted server, on Android, or before the App Store has them. */
export type PlansStatus = "loading" | "ready" | "unreachable" | "not-sold";

/** The offer: what Pro includes, and the store's price for each cycle. */
export function usePlanOptions() {
  const plans = useSoldPlans();
  const ids = (plans.data ?? []).flatMap(
    ({ apple_product_id }) => apple_product_id ?? [],
  );
  const products = useQuery({
    queryKey: storeProductsKey(ids),
    queryFn: async () => {
      const found = await readProducts(ids);
      if (found.length < ids.length)
        throw new Error("the store does not sell every plan");
      return found;
    },
    enabled: ids.length > 0,
  });
  const productOf = (plan: PlanResponse | undefined) =>
    products.data?.find(({ id }) => id === plan?.apple_product_id);
  const byTheMonth = productOf(
    plans.data?.find(({ duration }) => duration === "monthly"),
  );
  const options = (plans.data ?? []).flatMap((plan): PlanOption[] => {
    const product = productOf(plan);
    if (!product) return [];
    return [
      {
        cycle: plan.duration,
        price: product.displayPrice,
        monthly: plan.duration === "yearly" ? monthlyShare(product) : null,
        saving:
          plan.duration === "yearly" && byTheMonth
            ? savingOver(byTheMonth, product)
            : null,
      },
    ];
  });
  const status = (): PlansStatus => {
    if (!HAS_STORE) return "not-sold";
    if (plans.isError) return "unreachable";
    if (!plans.data) return "loading";
    if (ids.length === 0) return "not-sold";
    if (products.isError) return "unreachable";
    return products.data ? "ready" : "loading";
  };
  return {
    status: status(),
    features: plans.data?.[0]?.features ?? NO_FEATURES,
    options: options.sort((a) => (a.cycle === "monthly" ? -1 : 1)),
    retry: () => void (plans.isError ? plans.refetch() : products.refetch()),
  };
}
