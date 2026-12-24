import { beforeEach, describe, expect, it, vi } from "vitest";
import { isHeld } from "@/lib/holds";
import { type Session, useSessionStore } from "@/lib/session";

const store = vi.hoisted(() => ({
  buy: vi.fn(),
  unfinished: vi.fn(),
  owned: vi.fn(async () => []),
  sync: vi.fn(async () => true),
  finish: vi.fn(async () => undefined),
}));
vi.mock("./store", () => ({ store, listenToStore: () => () => undefined }));
const record = vi.hoisted(() => vi.fn(async () => ({ outcome: "active" })));
vi.mock("@/lib/api", () => ({
  ApiError: class extends Error {},
  api: {
    post: async (path: string) =>
      path.endsWith("/prepare")
        ? { product_id: "pro", account_token: "me" }
        : record(),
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
  beforeEach(() => {
    purchaseDesk.reset();
    store.finish.mockClear();
  });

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
    const asked = later<boolean>();
    store.sync.mockReturnValue(asked.promise);
    const restored = purchaseDesk.restore();
    expect(isHeld()).toBe(true);

    asked.answer(true);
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

// A request answers nobody once someone else is signed in, so its purchase stayed "being checked" for good.
it("lets go of a purchase when its person signs out, so the next one signed in can try it again", async () => {
  const person = (id: string): Session => ({
    origin: "https://api.test",
    token: `gmd_${id}`,
    user: { id, email: `${id}@example.test`, name: id },
  });
  const { setSession, setSignedOut } = useSessionStore.getState();
  const log = vi.spyOn(console, "warn").mockReturnValue();
  setSession(person("ada"));
  store.buy.mockResolvedValue({ sold: [] });
  await purchaseDesk.buy("monthly", "mobile_settings");
  record.mockReturnValueOnce(new Promise(() => undefined));
  const taken = purchaseDesk.purchased(BOUGHT);
  expect(isHeld()).toBe(true);

  setSignedOut();
  await taken;
  expect(isHeld()).toBe(false);
  expect(purchaseDesk.usePurchase.getState().phase).toEqual({ name: "idle" });
  expect(store.finish).not.toHaveBeenCalledWith(BOUGHT);

  setSession(person("ben"));
  await purchaseDesk.purchased(BOUGHT);
  expect(store.finish).toHaveBeenCalledWith(BOUGHT);
  log.mockRestore();
});
