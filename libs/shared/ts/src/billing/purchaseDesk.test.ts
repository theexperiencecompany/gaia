import { beforeEach, describe, expect, it, vi } from "vitest";
import type { ApplePurchaseResponse } from "../api/generated";
import { createPurchaseDesk } from "./purchaseDesk";
import type { StorePurchase, StoreSale } from "./purchaseDesk.types";

const BOUGHT: StorePurchase = { id: "t1", signed: "jws-1", isPending: false };
const ALREADY = new Error("409");
const active: ApplePurchaseResponse = { outcome: "active" };
const elsewhere: ApplePurchaseResponse = {
  outcome: "belongs_to_other_account",
  other_account: "a***@example.com",
};

/** A phone's store and GAIA's server, each holding what a real one would. */
function counter() {
  const held: StorePurchase[] = [];
  const finished: string[] = [];
  const owned: StorePurchase[] = [];
  const store = {
    buy: vi.fn(
      async (_product: string, _token: string): Promise<StoreSale> => ({
        sold: [],
      }),
    ),
    unfinished: vi.fn(async () =>
      held.filter(({ id }) => !finished.includes(id)),
    ),
    owned: async () => [...owned],
    sync: vi.fn(async () => true),
    finish: vi.fn(async ({ id }: StorePurchase) => {
      finished.push(id);
    }),
  };
  const server = {
    prepare: vi.fn(async () => ({ product_id: "pro", account_token: "me" })),
    record: vi.fn(async (_signed: string) => active),
  };
  const onPro = vi.fn();
  const onError = vi.fn();
  const desk = createPurchaseDesk({
    store,
    server,
    alreadyPays: (error) => error === ALREADY,
    onPro,
    onError,
  });
  return {
    desk,
    store,
    server,
    onPro,
    onError,
    held,
    owned,
    finished,
    phase: () => desk.usePurchase.getState().phase,
  };
}

describe("buying Pro on the phone", () => {
  let shop: ReturnType<typeof counter>;
  beforeEach(() => {
    shop = counter();
  });

  it("is done only once GAIA says so, and only then finishes with the store", async () => {
    let answer: (response: ApplePurchaseResponse) => void = () => undefined;
    shop.server.record.mockReturnValue(
      new Promise((resolve) => {
        answer = resolve;
      }),
    );
    await shop.desk.buy("yearly", "mobile_settings");
    expect(shop.server.prepare).toHaveBeenCalledWith(
      "yearly",
      "mobile_settings",
    );
    expect(shop.store.buy).toHaveBeenCalledWith("pro", "me");
    expect(shop.phase()).toEqual({ name: "opening" });

    const sold = shop.desk.purchased(BOUGHT);
    expect(shop.phase()).toEqual({ name: "confirming" });
    expect(shop.finished).toEqual([]);

    answer(active);
    await sold;
    expect(shop.phase()).toEqual({ name: "done" });
    expect(shop.finished).toEqual(["t1"]);
    expect(shop.onPro).toHaveBeenCalledOnce();
  });

  it("keeps a paid purchase GAIA could not be told about, and lands it on the next try", async () => {
    shop.held.push(BOUGHT);
    shop.server.record.mockRejectedValueOnce(new Error("offline"));
    await shop.desk.buy("monthly", "mobile_paywall");
    await shop.desk.purchased(BOUGHT);
    expect(shop.phase()).toEqual({ name: "unconfirmed" });
    expect(shop.finished).toEqual([]);

    await shop.desk.settleUnfinished();
    expect(shop.phase()).toEqual({ name: "done" });
    expect(shop.finished).toEqual(["t1"]);
  });

  it("lands a purchase left over from an earlier launch without showing anything", async () => {
    shop.held.push(BOUGHT);
    await shop.desk.settleUnfinished();
    expect(shop.phase()).toEqual({ name: "idle" });
    expect(shop.onPro).toHaveBeenCalledOnce();
    expect(shop.finished).toEqual(["t1"]);
  });

  it("checks one purchase once when the store reports it twice at the same time", async () => {
    shop.held.push(BOUGHT);
    await Promise.all([
      shop.desk.purchased(BOUGHT),
      shop.desk.settleUnfinished(),
    ]);
    expect(shop.server.record).toHaveBeenCalledOnce();
  });

  it("stays confirmed when only finishing with the store failed", async () => {
    shop.store.finish.mockRejectedValueOnce(new Error("store went away"));
    await shop.desk.buy("monthly", "mobile_paywall");
    await shop.desk.purchased(BOUGHT);
    expect(shop.phase()).toEqual({ name: "done" });
  });

  // The store's listener reports a purchase once, so buying again after a refund heard nothing.
  it.each([
    ["not_active", { name: "failed", reason: "unsure" }],
    ["active", { name: "done" }],
  ] as const)(
    "answers when the store hands back a purchase it had already reported: %s",
    async (outcome, phase) => {
      shop.server.record.mockResolvedValue({ outcome });
      shop.store.buy.mockResolvedValueOnce({ sold: [BOUGHT] });
      await shop.desk.buy("yearly", "mobile_settings");
      expect(shop.phase()).toEqual(phase);
    },
  );

  it("checks a new purchase once when the listener and the sheet both report it", async () => {
    shop.store.buy.mockImplementationOnce(async () => {
      void shop.desk.purchased(BOUGHT);
      return { sold: [BOUGHT] };
    });
    await shop.desk.buy("monthly", "mobile_paywall");
    expect(shop.phase()).toEqual({ name: "done" });
    expect(shop.server.record).toHaveBeenCalledOnce();
  });

  it("goes back to the offer when the person closes the store's sheet", async () => {
    shop.store.buy.mockResolvedValueOnce({ refused: "closed" });
    await shop.desk.buy("monthly", "mobile_paywall");
    expect(shop.phase()).toEqual({ name: "idle" });
  });

  it.each([
    ["blocked", "blocked"],
    ["failed", "store"],
  ] as const)(
    "says why a %s purchase did not happen",
    async (refusal, reason) => {
      shop.store.buy.mockResolvedValueOnce({ refused: refusal });
      await shop.desk.buy("monthly", "mobile_paywall");
      expect(shop.phase()).toEqual({ name: "failed", reason });
    },
  );

  // "You haven't been charged" was said about errors that come after Apple took the money.
  it("does not say what was charged when the store cannot tell", async () => {
    shop.store.buy.mockRejectedValueOnce(new Error("network-error"));
    await shop.desk.buy("monthly", "mobile_paywall");
    expect(shop.phase()).toEqual({ name: "failed", reason: "unsure" });
  });

  it("does not say what was charged when GAIA cannot check what is already paid for", async () => {
    shop.owned.push(BOUGHT);
    shop.server.record.mockRejectedValueOnce(new Error("offline"));
    await shop.desk.buy("monthly", "mobile_paywall");
    expect(shop.phase()).toEqual({ name: "failed", reason: "unsure" });
    expect(shop.store.buy).not.toHaveBeenCalled();
  });

  it("replaces a failure with the purchase that came through after it", async () => {
    shop.store.buy.mockRejectedValueOnce(new Error("network-error"));
    await shop.desk.buy("monthly", "mobile_paywall");

    await shop.desk.purchased({ ...BOUGHT, isPending: true });
    expect(shop.phase()).toEqual({ name: "waiting" });

    shop.desk.reset();
    shop.store.buy.mockRejectedValueOnce(new Error("network-error"));
    await shop.desk.buy("monthly", "mobile_paywall");
    await shop.desk.purchased(BOUGHT);
    expect(shop.phase()).toEqual({ name: "done" });
  });

  it("lets the person try again after a failure", async () => {
    shop.store.buy.mockResolvedValueOnce({ refused: "failed" });
    await shop.desk.buy("monthly", "mobile_paywall");
    await shop.desk.buy("monthly", "mobile_paywall");
    expect(shop.store.buy).toHaveBeenCalledTimes(2);
  });

  it("waits for an approval, and turns Pro on when it comes", async () => {
    shop.store.buy.mockResolvedValueOnce({ refused: "waiting" });
    await shop.desk.buy("monthly", "mobile_paywall");
    expect(shop.phase()).toEqual({ name: "waiting" });
    expect(shop.server.record).not.toHaveBeenCalled();

    await shop.desk.purchased(BOUGHT);
    expect(shop.phase()).toEqual({ name: "done" });
  });

  it("never opens the store for someone who already pays", async () => {
    shop.server.prepare.mockRejectedValueOnce(ALREADY);
    await shop.desk.buy("monthly", "mobile_paywall");
    expect(shop.phase()).toEqual({ name: "already-pro" });
    expect(shop.store.buy).not.toHaveBeenCalled();
    expect(shop.onPro).toHaveBeenCalledOnce();
  });

  it("never opens the store when its account already pays, here or on another GAIA account", async () => {
    shop.owned.push(BOUGHT);
    await shop.desk.buy("monthly", "mobile_paywall");
    expect(shop.phase()).toEqual({ name: "done" });

    shop.desk.reset();
    shop.server.record.mockResolvedValue(elsewhere);
    await shop.desk.buy("monthly", "mobile_paywall");
    expect(shop.phase()).toEqual({
      name: "other-account",
      account: "a***@example.com",
    });
    expect(shop.store.buy).not.toHaveBeenCalled();
  });

  it("charges nobody when GAIA cannot be reached first", async () => {
    shop.server.prepare.mockRejectedValueOnce(new Error("offline"));
    await shop.desk.buy("monthly", "mobile_paywall");
    expect(shop.phase()).toEqual({ name: "failed", reason: "server" });
    expect(shop.store.buy).not.toHaveBeenCalled();
  });

  // A purchase kept from before can land while Subscribe is still asking GAIA.
  it.each([
    ["fails", () => Promise.reject(new Error("offline"))],
    [
      "answers",
      () => Promise.resolve({ product_id: "pro", account_token: "me" }),
    ],
    ["says they already pay", () => Promise.reject(ALREADY)],
  ])(
    "keeps a purchase that landed first when the start of the next one %s",
    async (_, prepared) => {
      shop.server.prepare.mockImplementationOnce(async () => {
        await shop.desk.purchased(BOUGHT);
        return prepared();
      });
      await shop.desk.buy("monthly", "mobile_paywall");
      expect(shop.phase()).toEqual({ name: "done" });
      expect(shop.store.buy).not.toHaveBeenCalled();
    },
  );

  it("shows a purchase under way again when the offer is opened again", async () => {
    let answer: (response: ApplePurchaseResponse) => void = () => undefined;
    shop.server.record.mockReturnValueOnce(
      new Promise((resolve) => {
        answer = resolve;
      }),
    );
    await shop.desk.buy("monthly", "mobile_paywall");
    const sold = shop.desk.purchased(BOUGHT);
    shop.desk.reset();
    expect(shop.phase()).toEqual({ name: "confirming" });
    answer(active);
    await sold;
    expect(shop.phase()).toEqual({ name: "done" });
    shop.desk.reset();
    expect(shop.phase()).toEqual({ name: "idle" });
  });

  it("offers the plans again when the store holds nothing that is still unconfirmed", async () => {
    shop.server.record.mockRejectedValueOnce(new Error("offline"));
    await shop.desk.buy("monthly", "mobile_paywall");
    await shop.desk.purchased(BOUGHT);
    shop.desk.reset();
    expect(shop.phase()).toEqual({ name: "unconfirmed" });
    await shop.desk.settleUnfinished();
    expect(shop.phase()).toEqual({ name: "idle" });
  });

  it("stays unconfirmed while the store cannot be read", async () => {
    shop.server.record.mockRejectedValueOnce(new Error("offline"));
    await shop.desk.buy("monthly", "mobile_paywall");
    await shop.desk.purchased(BOUGHT);
    const failure = new Error("no store");
    shop.store.unfinished.mockRejectedValueOnce(failure);
    await shop.desk.settleUnfinished();
    expect(shop.phase()).toEqual({ name: "unconfirmed" });
    expect(shop.onError).toHaveBeenLastCalledWith(expect.any(String), failure);
  });

  it("takes one purchase at a time", async () => {
    await shop.desk.buy("monthly", "mobile_paywall");
    await shop.desk.buy("yearly", "mobile_paywall");
    expect(shop.server.prepare).toHaveBeenCalledOnce();
  });

  it("says nothing about a refusal once the offer was closed", async () => {
    shop.store.buy.mockImplementationOnce(async () => {
      shop.desk.reset();
      return { refused: "failed" };
    });
    await shop.desk.buy("monthly", "mobile_paywall");
    expect(shop.phase()).toEqual({ name: "idle" });
  });
});

describe("restoring a purchase", () => {
  it("turns Pro back on from what the store holds", async () => {
    const shop = counter();
    shop.owned.push(BOUGHT);
    expect(await shop.desk.restore()).toEqual({ name: "restored" });
    expect(shop.store.sync).toHaveBeenCalledOnce();
  });

  it("finds nothing, or nothing that is still active", async () => {
    const shop = counter();
    expect(await shop.desk.restore()).toEqual({ name: "nothing" });
    shop.owned.push(BOUGHT);
    shop.server.record.mockResolvedValue({ outcome: "not_active" });
    expect(await shop.desk.restore()).toEqual({ name: "nothing" });
  });

  it("names the account the purchase belongs to", async () => {
    const shop = counter();
    shop.owned.push(BOUGHT);
    shop.server.record.mockResolvedValue(elsewhere);
    expect(await shop.desk.restore()).toEqual({
      name: "other-account",
      account: "a***@example.com",
    });
  });

  it("tells a closed password box from a server that did not answer", async () => {
    const shop = counter();
    shop.owned.push(BOUGHT);
    shop.server.record.mockRejectedValueOnce(new Error("offline"));
    expect(await shop.desk.restore()).toEqual({ name: "unreachable" });
    shop.store.sync.mockResolvedValueOnce(false);
    expect(await shop.desk.restore()).toEqual({ name: "closed" });
    shop.onError.mockClear();
    shop.store.sync.mockRejectedValueOnce(new Error("no store"));
    expect(await shop.desk.restore()).toEqual({ name: "no-store" });
    expect(shop.onError).toHaveBeenCalledOnce();
  });
});
