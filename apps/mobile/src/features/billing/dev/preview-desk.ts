import { createPurchaseDesk, type PurchasePhase } from "@gaia/shared/billing";

const nothing = async (): Promise<never> => {
  throw new Error("nothing is bought from a preview");
};

/** A purchase desk stopped at one moment, with no store and no server behind it. */
export function previewDesk(phase: PurchasePhase) {
  const desk = createPurchaseDesk({
    store: {
      buy: nothing,
      unfinished: nothing,
      owned: nothing,
      sync: nothing,
      finish: nothing,
    },
    server: { prepare: nothing, record: nothing },
    alreadyPays: () => false,
    onPro: () => undefined,
    onError: () => undefined,
  });
  desk.usePurchase.setState({ phase });
  return desk;
}
