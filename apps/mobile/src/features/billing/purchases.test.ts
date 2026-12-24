import { beforeEach, describe, expect, it, vi } from "vitest";
import { isHeld } from "@/lib/holds";

const store = vi.hoisted(() => ({
  buy: vi.fn(),
  unfinished: vi.fn(),
  owned: vi.fn(async () => []),
  sync: vi.fn(),
  finish: vi.fn(async () => undefined),
}));
vi.mock("./store", () => ({ store, listenToStore: () => () => undefined }));
vi.mock("@/lib/api", () => ({
  ApiError: class extends Error {},
  api: {
    post: async (path: string) =>
      path.endsWith("/prepare")
        ? { product_id: "pro", account_token: "me" }
        : { outcome: "active" },
  },
}));
vi.mock("@/lib/query-client", () => ({
  queryClient: { invalidateQueries: async () => undefined },
}));
vi.mock("@/features/settings/settings-api", () => ({
  subscriptionStatusQuery: { queryKey: ["plan"] },
}));

const { purchaseDesk } = await import("./purchases");
const BOUGHT = { id: "1", signed: "jws", isPending: false };

/** A promise the test ends by hand. */
function later<T>() {
  let answer: (value: T) => void = () => undefined;
  const promise = new Promise<T>((resolve) => {
    answer = resolve;
  });
  return { promise, answer };
}

// A new version may start by itself: never over Apple's sheet or a purchase being confirmed.
describe("the app stays as it is while a purchase runs", () => {
  beforeEach(() => purchaseDesk.reset());

  it("from the tap on Subscribe until GAIA has the purchase", async () => {
    const sheet = later<{ sold: (typeof BOUGHT)[] }>();
    store.buy.mockReturnValue(sheet.promise);
    const bought = purchaseDesk.buy("monthly", "mobile_settings");
    await vi.waitFor(() => expect(store.buy).toHaveBeenCalled());
    expect(isHeld()).toBe(true);

    sheet.answer({ sold: [BOUGHT] });
    await bought;
    expect(isHeld()).toBe(false);
  });

  it("while a purchase is restored", async () => {
    const asked = later<void>();
    store.sync.mockReturnValue(asked.promise);
    const restored = purchaseDesk.restore();
    expect(isHeld()).toBe(true);

    asked.answer();
    await restored;
    expect(isHeld()).toBe(false);
  });

  it("while the store hands over what it sold earlier", async () => {
    const finished = later<undefined>();
    store.finish.mockReturnValueOnce(finished.promise);
    const taken = purchaseDesk.purchased(BOUGHT);
    await vi.waitFor(() => expect(store.finish).toHaveBeenCalled());
    expect(isHeld()).toBe(true);

    finished.answer(undefined);
    await taken;
    expect(isHeld()).toBe(false);
  });
});
