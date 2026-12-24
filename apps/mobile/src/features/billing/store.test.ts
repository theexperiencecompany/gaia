import { beforeEach, describe, expect, it, vi } from "vitest";
import { store } from "./store";

const requestPurchase = vi.hoisted(() => vi.fn());
const initConnection = vi.hoisted(() => vi.fn(async () => true));
vi.mock("expo-iap", () => ({
  initConnection,
  requestPurchase,
}));

const BOUGHT = { id: "7", purchaseToken: "jws", purchaseState: "purchased" };

/** Apple's sheet as the library reports it: a purchase, or a rejection that carries a code. */
describe("what came of opening Apple's sheet", () => {
  // First, while the store is not open yet: an open store is kept.
  it("sold nothing when the store itself did not open", async () => {
    const error = new Error("no store");
    initConnection.mockRejectedValueOnce(error);
    expect(await store.buy("pro", "me")).toEqual({ refused: "failed", error });
    expect(requestPurchase).not.toHaveBeenCalled();
  });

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

  it.each([
    "init-connection",
    "not-prepared",
    "query-product",
    "sku-not-found",
  ])("sold nothing when it stopped before the sheet: %s", async (code) => {
    const error = Object.assign(new Error(code), { code });
    requestPurchase.mockRejectedValue(error);
    expect(await store.buy("pro", "me")).toEqual({
      refused: "failed",
      error,
    });
  });

  it("throws on what it has no reason for", async () => {
    const failure = Object.assign(new Error("x"), { code: "network-error" });
    requestPurchase.mockRejectedValue(failure);
    await expect(store.buy("pro", "me")).rejects.toBe(failure);
  });
});
