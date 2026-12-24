import type { StorePorts, StorePurchase } from "@gaia/shared/billing";
import Storage from "expo-sqlite/kv-store";
import { showActions } from "@/components/card-kit/show-actions";
import { ApiError, api } from "@/lib/api";
import { currentSession } from "@/lib/session";
import type { StoreProduct } from "./store";

/** A purchase as the test server's pretend App Store signs it. */
interface SignedPurchase {
  id: string;
  signed: string;
}

/** What the person holding the phone can have the pretend store do. */
type Answer = "pay" | "unreachable" | "declined" | "approval" | "cancel";

/** One tap in the pretend store's sheet, over whatever is on screen. */
const askWhatHappens = (title: string): Promise<Answer> =>
  new Promise((resolve) => {
    const choice = (id: Answer, label: string) => ({
      id,
      label,
      onPress: () => resolve(id),
    });
    showActions(
      [
        choice("pay", "Pay"),
        choice("declined", "Declined"),
        choice("approval", "Needs approval"),
        choice("unreachable", "Paid, but GAIA unreachable"),
      ],
      // Closing comes first even when something was picked, and the first answer is the one kept.
      () => queueMicrotask(() => resolve("cancel")),
      title,
    );
  });

const personId = () => currentSession()?.user.id ?? "";
/** Kept over a restart, as Apple keeps what an app has not finished; by person, since each has a store account. */
const heldKey = () => `test-store.unfinished.${personId()}`;

function held(): SignedPurchase[] {
  const saved = Storage.getItemSync(heldKey());
  return saved ? (JSON.parse(saved) as SignedPurchase[]) : [];
}

function hold(purchases: readonly SignedPurchase[]): void {
  Storage.setItemSync(heldKey(), JSON.stringify(purchases));
}

const toPurchase = ({ id, signed }: SignedPurchase): StorePurchase => ({
  id,
  signed,
  isPending: false,
});

let products: StoreProduct[] = [];

export async function readTestProducts(ids: string[]): Promise<StoreProduct[]> {
  const sold = await api.get<
    { id: string; display_price: string; price: number; currency: string }[]
  >("/dev/store/products");
  products = sold.map(({ display_price, ...product }) => ({
    ...product,
    displayPrice: display_price,
  }));
  const wanted = new Set(ids);
  return products.filter(({ id }) => wanted.has(id));
}

/** The purchases whose first report to GAIA is to fail, as if the phone lost its connection. */
const cutOff = new Set<string>();

/** Fail the first report of a purchase that was to find GAIA unreachable; the next one goes through. */
export function reachGaia(signed: string): void {
  if (cutOff.delete(signed))
    throw new ApiError("The test store cut the connection.", 0);
}

/** The pretend App Store: its sheet asks what should happen, and the test server signs what was "paid". */
export const testStore: StorePorts = {
  buy: async (sku, accountToken) => {
    const price = products.find(({ id }) => id === sku)?.displayPrice ?? "";
    const answer = await askWhatHappens(
      `TEST STORE: nobody pays\nGAIA Pro ${price}`,
    );
    if (answer === "cancel") return { refused: "closed" };
    if (answer === "declined") return { refused: "failed" };
    if (answer === "approval") return { refused: "waiting" };
    const sold = await api.post<SignedPurchase>("/dev/store/purchases", {
      product_id: sku,
      account_token: accountToken,
    });
    hold([...held(), sold]);
    if (answer === "unreachable") cutOff.add(sold.signed);
    return { sold: [toPurchase(sold)] };
  },
  unfinished: async () => held().map(toPurchase),
  owned: async () => {
    const email = currentSession()?.user.email ?? "";
    const owned = await api.get<SignedPurchase[]>(
      `/dev/store/purchases/${encodeURIComponent(email)}`,
    );
    return owned.map(toPurchase);
  },
  sync: async () => true,
  finish: async ({ id }) =>
    hold(held().filter((purchase) => purchase.id !== id)),
};
