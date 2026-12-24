import { create } from "zustand";
import type {
  ApplePurchaseResponse,
  CheckoutSource,
  PlanDuration,
} from "../api/generated";
import type {
  PurchaseDeskPorts,
  PurchasePhase,
  RestoreOutcome,
  StorePurchase,
  StoreRefusal,
  StoreSale,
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

  /** Say what GAIA made of a purchase, to a person who is watching for it. */
  function showAnswer({ outcome, other_account }: ApplePurchaseResponse): void {
    if (!isShown(phase())) return;
    if (outcome === "active") show({ name: "done" });
    else if (outcome === "belongs_to_other_account")
      show({ name: "other-account", account: other_account ?? null });
    else show({ name: "failed", reason: "unsure" });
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
      showAnswer(await check(purchase));
    } catch (error) {
      onError("could not confirm a purchase", error);
      if (phase().name === "confirming") show({ name: "unconfirmed" });
    }
  }

  /** The store did not sell. */
  function refused(refusal: StoreRefusal): void {
    if (phase().name !== "opening") return;
    if (refusal === "closed") show({ name: "idle" });
    else if (refusal === "waiting") show({ name: "waiting" });
    else
      show({
        name: "failed",
        reason: refusal === "blocked" ? "blocked" : "store",
      });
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

  async function buy(
    cycle: PlanDuration,
    source: CheckoutSource,
  ): Promise<void> {
    if (WATCHED.has(phase().name)) return;
    show({ name: "opening" });
    let prepared: Awaited<ReturnType<typeof server.prepare>>;
    try {
      prepared = await server.prepare(cycle, source);
    } catch (error) {
      if (alreadyPays(error)) {
        onPro();
        show({ name: "already-pro" });
        return;
      }
      onError("could not start a purchase", error);
      show({ name: "failed", reason: "server" });
      return;
    }
    try {
      // The store would refuse a second purchase with no reason, so look before its sheet opens.
      const owned = await acceptOwned();
      if (owned) {
        showAnswer(owned);
        return;
      }
    } catch (error) {
      onError("could not check what is already paid for", error);
      show({ name: "failed", reason: "unsure" });
      return;
    }
    let sale: StoreSale;
    try {
      sale = await store.buy(prepared.product_id, prepared.account_token);
    } catch (error) {
      onError("the store did not say whether it sold", error);
      if (phase().name === "opening")
        show({ name: "failed", reason: "unsure" });
      return;
    }
    if ("refused" in sale) {
      if (sale.error) onError("the store did not sell", sale.error);
      refused(sale.refused);
    } else for (const purchase of sale.sold) await purchased(purchase);
  }

  /** Confirm what was paid for and never accepted; the store keeps it until then. */
  async function settleUnfinished(): Promise<void> {
    for (const purchase of await store.unfinished()) await purchased(purchase);
  }

  async function restore(): Promise<RestoreOutcome> {
    try {
      await store.sync();
    } catch {
      return { name: "closed" };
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
    /** Forget an answer that was read. A purchase still with the store is not forgotten by it. */
    reset: () => show({ name: "idle" }),
  };
}
