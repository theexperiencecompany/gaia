import { beforeEach, describe, expect, it, vi } from "vitest";
import { store } from "./store";

const requestPurchase = vi.hoisted(() => vi.fn());
vi.mock("expo-iap", () => ({
  initConnection: async () => true,
  requestPurchase,
}));

const BOUGHT = { id: "7", purchaseToken: "jws", purchaseState: "purchased" };

/** Apple's sheet as the library reports it: a purchase, or a rejection that carries a code. */
describe("what came of opening Apple's sheet", () => {
  beforeEach(() => {
    requestPurchase.mockReset();
  });

  it("hands over the purchase the sheet made", async () => {
    requestPurchase.mockResolvedValue(BOUGHT);
    expect(await store.buy("pro", "me")).toEqual({
      sold: [{ id: "7", signed: "jws", isPending: false }],
    });
    expect(requestPurchase).toHaveBeenCalledWith({
      type: "subs",
      request: { apple: { sku: "pro", appAccountToken: "me" } },
    });
  });

  // Closing the sheet used to read "That payment didn't go through."
  it.each([
    ["user-cancelled", { refused: "closed" }],
    ["deferred-payment", { refused: "waiting" }],
    ["iap-not-available", { refused: "blocked" }],
    ["purchase-in-progress", { sold: [] }],
  ])("reads %s from the rejection", async (code, sale) => {
    requestPurchase.mockRejectedValue(Object.assign(new Error(code), { code }));
    expect(await store.buy("pro", "me")).toEqual(sale);
  });

  it("throws on what it has no reason for", async () => {
    const failure = Object.assign(new Error("x"), { code: "network-error" });
    requestPurchase.mockRejectedValue(failure);
    await expect(store.buy("pro", "me")).rejects.toBe(failure);
  });
});
