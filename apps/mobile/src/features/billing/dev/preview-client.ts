import { MutationCache, QueryClient } from "@tanstack/react-query";
import { subscriptionStatusQuery } from "@/features/settings/settings-api";
import { storePlansKey, storeProductsKey } from "../usePlanOptions";
import { type PlanState, PREVIEW_PLANS, PREVIEW_PRODUCTS } from "./states";

/** A query client that already holds every answer the screen asks for, so nothing is fetched. */
export function answering({
  status,
  sells = "products",
}: Pick<PlanState, "status" | "sells">): QueryClient {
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
