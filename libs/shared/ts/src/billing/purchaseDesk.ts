import { create } from "zustand";
import type {
  ApplePurchaseResponse,
  CheckoutSource,
  PlanDuration,
  PreparedApplePurchase,
} from "../api/generated";
import type {
  PurchaseDeskPorts,
  PurchasePhase,
  RestoreOutcome,
  StorePurchase,
  StoreRefusal,
} from "./purchaseDesk.types";

/** The phases in which the person is watching, so an answer is shown and not only kept. */
const WATCHED = new Set<PurchasePhase["name"]>([
  "opening",
  "confirming",
  "unconfirmed",
  "waiting",
]);

/** A failed purchase is not being worked on, but one that comes through after all is news. */
const isShown = ({ name }: PurchasePhase) =>
  WATCHED.has(name) || name === "failed";

/** What the screen says once the store did not sell. */
const AFTER_REFUSAL: Record<StoreRefusal, PurchasePhase> = {
  closed: { name: "idle" },
  waiting: { name: "waiting" },
  blocked: { name: "failed", reason: "blocked" },
  failed: { name: "failed", reason: "store" },
};

/** What the screen says once GAIA has looked at a purchase. */
function answerOf({
  outcome,
  other_account,
}: ApplePurchaseResponse): PurchasePhase {
  switch (outcome) {
    case "active":
      return { name: "done" };
    case "belongs_to_other_account":
      return { name: "other-account", account: other_account ?? null };
    case "not_active":
      return { name: "failed", reason: "unsure" };
  }
}

/**
 * Buying Pro from the phone's store, from the tap to GAIA's own yes.
 *
 * The store takes the money and GAIA decides whether Pro is on, so a purchase stays unfinished
 * with the store until GAIA has accepted it: the store hands it back on the next launch.
 */
export function createPurchaseDesk({
  store,
  server,
  alreadyPays,
  onPro,
  onError,
}: PurchaseDeskPorts) {
  const usePurchase = create<{ phase: PurchasePhase }>(() => ({
    phase: { name: "idle" },
  }));
  const phase = () => usePurchase.getState().phase;
  const show = (next: PurchasePhase) => usePurchase.setState({ phase: next });

  /** Show nothing of a purchase; one the store still holds is not lost by it. */
  const forget = () => show({ name: "idle" });

  /** One check per purchase at a time: the store's listener and a relaunch may both report it. */
  const checking = new Map<string, Promise<ApplePurchaseResponse>>();

  async function accept(
    purchase: StorePurchase,
  ): Promise<ApplePurchaseResponse> {
    const answer = await server.record(purchase.signed);
    if (answer.outcome === "active") onPro();
    try {
      await store.finish(purchase);
    } catch (error) {
      // GAIA has it; the store only hands it back once more.
      onError("could not finish a purchase", error);
    }
    return answer;
  }

  function check(purchase: StorePurchase): Promise<ApplePurchaseResponse> {
    const running = checking.get(purchase.id);
    if (running) return running;
    const answer = accept(purchase).finally(() => checking.delete(purchase.id));
    checking.set(purchase.id, answer);
    return answer;
  }

  /** The store sold something, now or while the app was closed. */
  async function purchased(purchase: StorePurchase): Promise<void> {
    if (purchase.isPending) {
      if (phase().name === "opening" || phase().name === "failed")
        show({ name: "waiting" });
      return;
    }
    if (isShown(phase())) show({ name: "confirming" });
    try {
      const answer = await check(purchase);
      if (isShown(phase())) show(answerOf(answer));
    } catch (error) {
      onError("could not confirm a purchase", error);
      if (phase().name === "confirming") show({ name: "unconfirmed" });
    }
  }

  /** Accept what this store account already pays for; null when nothing it holds is active. */
  async function acceptOwned(): Promise<ApplePurchaseResponse | null> {
    let elsewhere: ApplePurchaseResponse | null = null;
    for (const purchase of await store.owned()) {
      const answer = await check(purchase);
      if (answer.outcome === "active") return answer;
      if (answer.outcome === "belongs_to_other_account") elsewhere = answer;
    }
    return elsewhere;
  }

  /** Ask GAIA what to buy, or say why nothing can be. */
  async function prepare(
    cycle: PlanDuration,
    source: CheckoutSource,
  ): Promise<PreparedApplePurchase | PurchasePhase> {
    try {
      return await server.prepare(cycle, source);
    } catch (error) {
      if (alreadyPays(error)) {
        onPro();
        return { name: "already-pro" };
      }
      onError("could not start a purchase", error);
      return { name: "failed", reason: "server" };
    }
  }

  /** What to show instead of the store's sheet: it would refuse a second purchase with no reason. */
  async function findOwned(): Promise<PurchasePhase | null> {
    try {
      const owned = await acceptOwned();
      return owned && answerOf(owned);
    } catch (error) {
      onError("could not check what is already paid for", error);
      return { name: "failed", reason: "unsure" };
    }
  }

  /** Open the store's sheet and wait for what it sold, or why it did not. */
  async function sell({
    product_id,
    account_token,
  }: PreparedApplePurchase): Promise<StorePurchase[] | PurchasePhase> {
    try {
      const sale = await store.buy(product_id, account_token);
      if ("sold" in sale) return sale.sold;
      if (sale.error) onError("the store did not sell", sale.error);
      return AFTER_REFUSAL[sale.refused];
    } catch (error) {
      onError("the store did not say whether it sold", error);
      return { name: "failed", reason: "unsure" };
    }
  }

  async function buy(
    cycle: PlanDuration,
    source: CheckoutSource,
  ): Promise<void> {
    if (WATCHED.has(phase().name)) return;
    const opening: PurchasePhase = { name: "opening" };
    show(opening);
    // A purchase kept from before can land meanwhile, and the person can sign out.
    const isStillOpening = () => phase() === opening;
    const showNext = (next: PurchasePhase) => {
      if (isStillOpening()) show(next);
    };

    const prepared = await prepare(cycle, source);
    if ("name" in prepared) return showNext(prepared);
    if (!isStillOpening()) return;
    const owned = await findOwned();
    if (owned) return showNext(owned);
    if (!isStillOpening()) return;
    const sold = await sell(prepared);
    if ("name" in sold) return showNext(sold);
    for (const purchase of sold) await purchased(purchase);
  }

  /** Confirm what was paid for and never accepted; the store keeps it until then. */
  async function settleUnfinished(): Promise<void> {
    let unfinished: StorePurchase[];
    try {
      unfinished = await store.unfinished();
    } catch (error) {
      onError("could not read the store", error);
      return;
    }
    for (const purchase of unfinished) await purchased(purchase);
    // With nothing left to confirm, the way on is to restore or to subscribe.
    if (unfinished.length === 0 && phase().name === "unconfirmed") forget();
  }

  async function restore(): Promise<RestoreOutcome> {
    try {
      if (!(await store.sync())) return { name: "closed" };
    } catch (error) {
      onError("the store did not look again", error);
      return { name: "no-store" };
    }
    try {
      const answer = await acceptOwned();
      if (!answer) return { name: "nothing" };
      return answer.outcome === "active"
        ? { name: "restored" }
        : { name: "other-account", account: answer.other_account ?? null };
    } catch (error) {
      onError("could not restore", error);
      return { name: "unreachable" };
    }
  }

  return {
    usePurchase,
    buy,
    purchased,
    settleUnfinished,
    restore,
    /** Clear an answer that was read; a paid purchase still being confirmed stays on screen. */
    reset: () => {
      const { name } = phase();
      if (name !== "confirming" && name !== "unconfirmed") forget();
    },
    forget,
  };
}
