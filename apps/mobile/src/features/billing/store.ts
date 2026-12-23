import type { StorePurchase, StoreRefusal } from "@gaia/shared/billing";
import type { ErrorCode, Purchase } from "expo-iap";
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

/** Loaded on first use: a build without the native store must still open every other screen. */
const library = () => import("expo-iap");

let connection: ReturnType<typeof library> | null = null;

async function open() {
  const iap = await library();
  await iap.initConnection();
  return iap;
}

/** Open the store once; a failed try is forgotten, so the next call tries again. */
function connect(): ReturnType<typeof library> {
  connection ??= open().catch((error: unknown) => {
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

const REFUSALS: Partial<Record<`${ErrorCode}`, StoreRefusal>> = {
  "user-cancelled": "closed",
  "deferred-payment": "waiting",
  pending: "waiting",
  "billing-unavailable": "blocked",
  "iap-not-available": "blocked",
};

/** Hear every purchase and refusal, including one approved or renewed while no purchase screen is open. */
export function listenToStore(
  onPurchase: (purchase: StorePurchase) => void,
  onRefusal: (refusal: StoreRefusal) => void,
  onError: (error: unknown) => void,
): () => void {
  let isListening = true;
  const listeners: { remove: () => void }[] = [];
  library()
    .then((iap) => {
      if (!isListening) return;
      listeners.push(
        iap.purchaseUpdatedListener((purchase) =>
          onPurchase(toStorePurchase(purchase)),
        ),
        iap.purchaseErrorListener(({ code }) => {
          // The first purchase is still running; this is not its failure.
          if (code === "purchase-in-progress") return;
          onRefusal((code && REFUSALS[code]) || "failed");
        }),
      );
    })
    .catch(onError);
  return () => {
    isListening = false;
    for (const listener of listeners) listener.remove();
  };
}

export async function readProducts(ids: string[]): Promise<StoreProduct[]> {
  const { fetchProducts } = await connect();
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
  const { canMakePaymentsIOS } = await connect();
  return canMakePaymentsIOS();
}

export const store = {
  buy: async (sku: string, appAccountToken: string) => {
    const { requestPurchase } = await connect();
    await requestPurchase({
      type: "subs",
      request: { apple: { sku, appAccountToken } },
    });
  },
  unfinished: async () => {
    const { getPendingTransactionsIOS } = await connect();
    return (await getPendingTransactionsIOS()).map(toStorePurchase);
  },
  owned: async () => {
    const { getAvailablePurchases } = await connect();
    const owned = await getAvailablePurchases({
      onlyIncludeActiveItemsIOS: true,
    });
    return owned.map(toStorePurchase);
  },
  sync: async () => {
    const { restorePurchases } = await connect();
    await restorePurchases();
  },
  finish: async ({ id }: StorePurchase) => {
    const purchase = purchases.get(id);
    if (!purchase) throw new Error(`the store never reported purchase ${id}`);
    const { finishTransaction } = await connect();
    await finishTransaction({ purchase, isConsumable: false });
    purchases.delete(id);
  },
};
