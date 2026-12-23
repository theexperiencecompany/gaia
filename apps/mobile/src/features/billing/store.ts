import type { StorePurchase, StoreRefusal } from "@gaia/shared/billing";
import {
  canMakePaymentsIOS,
  ErrorCode,
  fetchProducts,
  finishTransaction,
  getAvailablePurchases,
  getPendingTransactionsIOS,
  initConnection,
  type Purchase,
  purchaseErrorListener,
  purchaseUpdatedListener,
  requestPurchase,
  restorePurchases,
} from "expo-iap";
import { Platform } from "react-native";

/** The App Store is the only store GAIA sells in; Google Play comes later. */
export const HAS_STORE = Platform.OS === "ios";

/** A plan as the store sells it, in the buyer's own currency. */
export interface StoreProduct {
  id: string;
  /** Written by the store, with its symbol: "$33.99". */
  displayPrice: string;
  price: number | null;
  currency: string;
}

let connection: Promise<boolean> | null = null;

/** Open the store once; a failed try is forgotten, so the next call tries again. */
function connect(): Promise<boolean> {
  connection ??= initConnection().catch((error: unknown) => {
    connection = null;
    throw error;
  });
  return connection;
}

/** The store's own objects, kept to finish the purchase they came as. */
const purchases = new Map<string, Purchase>();

function toStorePurchase(purchase: Purchase): StorePurchase {
  purchases.set(purchase.id, purchase);
  return {
    id: purchase.id,
    signed: purchase.purchaseToken ?? "",
    isPending: purchase.purchaseState === "pending",
  };
}

const REFUSALS: Partial<Record<string, StoreRefusal>> = {
  [ErrorCode.UserCancelled]: "closed",
  [ErrorCode.DeferredPayment]: "waiting",
  [ErrorCode.Pending]: "waiting",
  [ErrorCode.BillingUnavailable]: "blocked",
  [ErrorCode.IapNotAvailable]: "blocked",
};

/** Hear every purchase and refusal, including one approved or renewed while no purchase screen is open. */
export function listenToStore(
  onPurchase: (purchase: StorePurchase) => void,
  onRefusal: (refusal: StoreRefusal) => void,
): () => void {
  const bought = purchaseUpdatedListener((purchase) =>
    onPurchase(toStorePurchase(purchase)),
  );
  const refused = purchaseErrorListener(({ code }) => {
    // The first purchase is still running; this is not its failure.
    if (code === ErrorCode.PurchaseInProgress) return;
    onRefusal((code && REFUSALS[code]) || "failed");
  });
  return () => {
    bought.remove();
    refused.remove();
  };
}

export async function readProducts(ids: string[]): Promise<StoreProduct[]> {
  await connect();
  const products = (await fetchProducts({ skus: ids, type: "subs" })) ?? [];
  return products.map(({ id, displayPrice, price, currency }) => ({
    id,
    displayPrice,
    price: price ?? null,
    currency,
  }));
}

/** Whether this phone may buy at all: Screen Time can forbid it. */
export async function canBuy(): Promise<boolean> {
  await connect();
  return canMakePaymentsIOS();
}

export const store = {
  buy: async (sku: string, appAccountToken: string) => {
    await connect();
    await requestPurchase({
      type: "subs",
      request: { apple: { sku, appAccountToken } },
    });
  },
  unfinished: async () => {
    await connect();
    return (await getPendingTransactionsIOS()).map(toStorePurchase);
  },
  owned: async () => {
    await connect();
    const owned = await getAvailablePurchases({
      onlyIncludeActiveItemsIOS: true,
    });
    return owned.map(toStorePurchase);
  },
  sync: async () => {
    await connect();
    await restorePurchases();
  },
  finish: async ({ id }: StorePurchase) => {
    const purchase = purchases.get(id);
    if (!purchase) throw new Error(`the store never reported purchase ${id}`);
    await finishTransaction({ purchase, isConsumable: false });
    purchases.delete(id);
  },
};
