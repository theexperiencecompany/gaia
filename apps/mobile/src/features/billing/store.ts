import type {
  StorePorts,
  StorePurchase,
  StoreRefusal,
  StoreSale,
} from "@gaia/shared/billing";
import type { ErrorCode, Purchase, PurchaseError } from "expo-iap";
import { Platform } from "react-native";
import { isTestPerson } from "@/lib/test-server";
import { readTestProducts, testStore } from "./test-store";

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
  // The library stops with these before Apple's sheet opens.
  "init-connection": "failed",
  "not-prepared": "failed",
  "query-product": "failed",
  "sku-not-found": "failed",
};

const codeOf = (error: unknown) => (error as Partial<PurchaseError>).code;

/** Read a purchase the store turned down; one that may have been charged is thrown on. */
function toSale(error: unknown): StoreSale {
  const code = codeOf(error);
  // The first purchase still has the sheet; this is not its failure.
  if (code === "purchase-in-progress") return { sold: [] };
  const refused = code && REFUSALS[code];
  if (!refused) throw error;
  return refused === "failed" ? { refused, error } : { refused };
}

/** Hear every purchase, including one approved or renewed while no purchase screen is open. */
export function listenToStore(
  onPurchase: (purchase: StorePurchase) => void,
  onError: (error: unknown) => void,
): () => void {
  let isListening = true;
  let listener: { remove: () => void } | undefined;
  library()
    .then((iap) => {
      if (!isListening) return;
      listener = iap.purchaseUpdatedListener((purchase) => {
        // Apple's own purchase is no test person's: it waits for someone real.
        if (!isTestPerson()) onPurchase(toStorePurchase(purchase));
      });
    })
    .catch(onError);
  return () => {
    isListening = false;
    listener?.remove();
  };
}

export async function readProducts(ids: string[]): Promise<StoreProduct[]> {
  if (isTestPerson()) return readTestProducts(ids);
  const { fetchProducts } = await connect();
  const products = (await fetchProducts({ skus: ids, type: "subs" })) ?? [];
  return products.map(({ id, displayPrice, price, currency }) => ({
    id,
    displayPrice,
    price: price ?? null,
    currency,
  }));
}

const appStore: StorePorts = {
  buy: async (sku: string, appAccountToken: string): Promise<StoreSale> => {
    let requestPurchase: Awaited<ReturnType<typeof connect>>["requestPurchase"];
    try {
      ({ requestPurchase } = await connect());
    } catch (error) {
      return { refused: "failed", error };
    }
    try {
      const sold = await requestPurchase({
        type: "subs",
        request: { apple: { sku, appAccountToken } },
      });
      return { sold: [sold ?? []].flat().map(toStorePurchase) };
    } catch (error) {
      return toSale(error);
    }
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
    try {
      await restorePurchases();
      return true;
    } catch (error) {
      if (codeOf(error) === "user-cancelled") return false;
      throw error;
    }
  },
  finish: async ({ id }: StorePurchase) => {
    const purchase = purchases.get(id);
    if (!purchase) throw new Error(`the store never reported purchase ${id}`);
    const { finishTransaction } = await connect();
    await finishTransaction({ purchase, isConsumable: false });
    purchases.delete(id);
  },
};

const storeNow = (): StorePorts => (isTestPerson() ? testStore : appStore);

/** The store of whoever is signed in: Apple's, or in GAIA Dev a test person's pretend one. */
export const store: StorePorts = {
  buy: (...order) => storeNow().buy(...order),
  unfinished: () => storeNow().unfinished(),
  owned: () => storeNow().owned(),
  sync: () => storeNow().sync(),
  finish: (purchase) => storeNow().finish(purchase),
};
