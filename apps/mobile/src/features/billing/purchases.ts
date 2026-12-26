import type {
  ApplePurchaseResponse,
  PreparedApplePurchase,
} from "@gaia/shared/api/generated";
import { createPurchaseDesk } from "@gaia/shared/billing";
import { useEffect } from "react";
import { AppState } from "react-native";
import { subscriptionStatusQuery } from "@/features/settings/settings-api";
import { ApiError, api } from "@/lib/api";
import { holdWhile } from "@/lib/holds";
import { queryClient } from "@/lib/query-client";
import { onPersonChange } from "@/lib/session";
import { listenToStore, store } from "./store";
import { reachGaia } from "./test-store";

const HTTP_CONFLICT = 409;

const report = (what: string, error: unknown) =>
  console.warn(`[billing] ${what}:`, error);

/** Fail a request once its person is gone: apiRequest never answers it, and its purchase must be tried again. */
function whileSignedIn<T>(request: Promise<T>): Promise<T> {
  let stopWatching: () => void = () => undefined;
  const gone = new Promise<never>((_, reject) => {
    stopWatching = onPersonChange(() =>
      reject(new Error("someone else is signed in, or no one")),
    );
  });
  return Promise.race([request, gone]).finally(() => stopWatching());
}

const desk = createPurchaseDesk({
  store,
  server: {
    prepare: (billing_cycle, source) =>
      whileSignedIn(
        api.post<PreparedApplePurchase>("/payments/apple/prepare", {
          billing_cycle,
          source,
        }),
      ),
    record: async (signed_transaction) => {
      reachGaia(signed_transaction);
      return whileSignedIn(
        api.post<ApplePurchaseResponse>("/payments/apple/transactions", {
          signed_transaction,
        }),
      );
    },
  },
  alreadyPays: (error) =>
    error instanceof ApiError && error.status === HTTP_CONFLICT,
  onPro: () => {
    void queryClient.invalidateQueries({
      queryKey: subscriptionStatusQuery.queryKey,
    });
    // The chats were refused until now.
    void queryClient.invalidateQueries({ queryKey: ["chat"] });
  },
  onError: report,
});

onPersonChange(desk.forget);

/** The one place this phone buys Pro. The app never restarts on a new version while it is at work. */
export const purchaseDesk: typeof desk = {
  ...desk,
  buy: (...order) => holdWhile(desk.buy(...order)),
  purchased: (purchase) => holdWhile(desk.purchased(purchase)),
  settleUnfinished: () => holdWhile(desk.settleUnfinished()),
  restore: () => holdWhile(desk.restore()),
};

const settle = () => void purchaseDesk.settleUnfinished();

/** Take every purchase the store reports while someone is signed in, and any it kept from before. */
export function usePurchaseUpdates(isSelling: boolean): void {
  useEffect(() => {
    if (!isSelling) return;
    const stopListening = listenToStore(
      (purchase) => void purchaseDesk.purchased(purchase),
      (error) => report("could not listen to the store", error),
    );
    settle();
    const resumed = AppState.addEventListener("change", (state) => {
      if (state === "active") settle();
    });
    return () => {
      stopListening();
      resumed.remove();
    };
  }, [isSelling]);
}
