import type { ApplePurchaseResponse } from "@gaia/shared/api/generated";
import { createPurchaseDesk, type StoreSale } from "@gaia/shared/billing";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { useSessionStore } from "@/lib/session";
import { PurchaseDeskContext } from "./purchase-desk";
import { usePlanStore } from "./usePlanStore";

const get = vi.hoisted(() => vi.fn());
const readProducts = vi.hoisted(() => vi.fn());
vi.mock("@/lib/api", async (actual) => ({
  ...(await actual<object>()),
  api: { get },
}));
vi.mock("./store", () => ({
  HAS_STORE: true,
  readProducts,
  store: {},
  listenToStore: () => () => undefined,
}));
vi.mock("sonner-native", () => ({ toast: { success: vi.fn() } }));

const SOLD = [
  { duration: "yearly", apple_product_id: "year", features: [] },
  { duration: "monthly", apple_product_id: "month", features: [] },
];
const PRICES = [
  { id: "month", displayPrice: "$33.99", price: 33.99, currency: "USD" },
  { id: "year", displayPrice: "$339.99", price: 339.99, currency: "USD" },
];
const BOUGHT = { id: "1", signed: "jws", isPending: false };

function openStore() {
  const record = vi.fn<() => Promise<ApplePurchaseResponse>>(async () => ({
    outcome: "active",
    other_account: null,
  }));
  const store = {
    buy: vi.fn(
      async (_product: string, _token: string): Promise<StoreSale> => ({
        sold: [BOUGHT],
      }),
    ),
    unfinished: async () => [BOUGHT],
    owned: async () => [],
    sync: async () => true,
    finish: async () => undefined,
  };
  const prepare = vi.fn(async (_cycle: string, _source: string) => ({
    product_id: "pro",
    account_token: "ada",
  }));
  const desk = createPurchaseDesk({
    store,
    server: { prepare, record },
    alreadyPays: () => false,
    onPro: () => undefined,
    onError: () => undefined,
  });
  const client = new QueryClient({ defaultOptions: { queries: { retry: 0 } } });
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>
      <PurchaseDeskContext value={desk}>{children}</PurchaseDeskContext>
    </QueryClientProvider>
  );
  const { result } = renderHook(usePlanStore, { wrapper });
  return { desk, record, store, prepare, now: () => result.current };
}

beforeEach(() => {
  get.mockReset().mockResolvedValue(SOLD);
  readProducts.mockReset().mockResolvedValue(PRICES);
  useSessionStore.getState().setSession({
    origin: "https://api.test",
    token: "gmd_ada",
    user: { id: "ada", email: "ada@example.test", name: "Ada" },
  });
});

describe("the plans", () => {
  it("are the store's own prices, and what a year saves", async () => {
    const { now } = openStore();
    expect(now()).toMatchObject({ status: "loading", offers: [] });
    await waitFor(() => expect(now().status).toBe("ready"));
    expect(now().offers).toEqual([
      { length: "monthly", price: "$33.99" },
      {
        length: "yearly",
        price: "$339.99",
        perMonth: "$28.33",
        saving: "Save 17%",
      },
    ]);
  });

  it("are not sold where the server sells none in the App Store", async () => {
    get.mockResolvedValue([{ ...SOLD[0], apple_product_id: null }]);
    const { now } = openStore();
    await waitFor(() => expect(now().status).toBe("not-sold"));
    expect(readProducts).not.toHaveBeenCalled();
  });

  it.each([
    ["GAIA", get],
    ["the App Store", readProducts],
  ])(
    "can be asked for again when %s could not be reached",
    async (_, fails) => {
      fails.mockRejectedValueOnce(new Error("offline"));
      const { now } = openStore();
      await waitFor(() => expect(now().status).toBe("unreachable"));
      act(() => now().retry());
      await waitFor(() => expect(now().status).toBe("ready"));
    },
  );
});

describe("a purchase from onboarding", () => {
  it("is asked for as onboarding's, and ends when GAIA says it is paid", async () => {
    const { now, prepare } = openStore();
    await act(async () => now().buy("yearly"));
    expect(prepare).toHaveBeenCalledWith("yearly", "mobile_onboarding");
    expect(now().phase).toEqual({ name: "done" });
  });

  it("keeps the plans waiting while the store's sheet is open", async () => {
    const { now, store } = openStore();
    store.buy.mockReturnValue(new Promise(() => undefined));
    await act(async () => now().buy("monthly"));
    expect(now()).toMatchObject({ phase: { name: "opening" }, isBusy: true });
  });

  it("says what went wrong, in the words that fit what was charged", async () => {
    const { now, store } = openStore();
    store.buy.mockRejectedValue(new Error("network-error"));
    await act(async () => now().buy("monthly"));
    expect(now().problem).toContain("If Apple charged you");
    expect(now().isBusy).toBe(false);
  });
});

describe("leaving a purchase that is not confirmed yet", () => {
  async function leave() {
    const shop = openStore();
    shop.record.mockRejectedValue(new Error("offline"));
    await act(async () => shop.now().buy("monthly"));
    expect(shop.now().phase).toEqual({ name: "unconfirmed" });
    act(() => shop.now().dismiss());
    expect(shop.now().phase).toEqual({ name: "idle" });
    return shop;
  }

  it("stays out of the way while GAIA still cannot be reached", async () => {
    const { now, desk } = await leave();
    await act(async () => desk.settleUnfinished());
    expect(now().phase).toEqual({ name: "idle" });
  });

  it("comes back as paid once GAIA has it", async () => {
    const { now, desk, record } = await leave();
    record.mockResolvedValue({ outcome: "active", other_account: null });
    await act(async () => desk.settleUnfinished());
    expect(now().phase).toEqual({ name: "done" });
  });

  it("shows the same purchase again on another tap, and never sells a second", async () => {
    const { now, store } = await leave();
    await act(async () => now().buy("yearly"));
    expect(now().phase).toEqual({ name: "unconfirmed" });
    expect(store.buy).toHaveBeenCalledOnce();
  });
});

describe("leaving one that waits for an approval", () => {
  async function leave() {
    const shop = openStore();
    shop.store.buy.mockResolvedValueOnce({ refused: "waiting" });
    await act(async () => shop.now().buy("monthly"));
    expect(shop.now().phase).toEqual({ name: "waiting" });
    act(() => shop.now().dismiss());
    expect(shop.now().phase).toEqual({ name: "idle" });
    return shop;
  }

  it("comes back as paid when it is approved", async () => {
    const { now, desk } = await leave();
    await act(async () => desk.purchased(BOUGHT));
    expect(now().phase).toEqual({ name: "done" });
  });

  it("lets them buy again without waiting for it", async () => {
    const { now, store } = await leave();
    await act(async () => now().buy("yearly"));
    expect(store.buy).toHaveBeenCalledTimes(2);
    expect(now().phase).toEqual({ name: "done" });
  });
});

it("is over once they leave an answer that waits for nothing", async () => {
  const { now, record } = openStore();
  record.mockResolvedValue({
    outcome: "belongs_to_other_account",
    other_account: null,
  });
  await act(async () => now().buy("monthly"));
  expect(now().phase.name).toBe("other-account");
  act(() => now().dismiss());
  expect(now().phase).toEqual({ name: "idle" });
});
