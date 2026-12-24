import type {
  ApplePurchaseResponse,
  CheckoutSource,
  PlanDuration,
  PreparedApplePurchase,
} from "../api/generated";

/** A purchase the store holds, with the words the store signed about it. */
export interface StorePurchase {
  id: string;
  signed: string;
  /** Waiting for someone else to approve it; nothing was charged. */
  isPending: boolean;
}

/** Why the store did not sell. */
export type StoreRefusal = "closed" | "waiting" | "blocked" | "failed";

/** What came of opening the store's sheet. */
export type StoreSale =
  | {
      /** Empty while an earlier purchase still has the sheet, which answers for both. */
      sold: StorePurchase[];
    }
  /** Nothing was charged. */
  | { refused: StoreRefusal; error?: unknown };

/** The phone's store, one adapter per platform. */
export interface StorePorts {
  /** Open the store's own sheet and wait for its answer; rejects when it may have charged. */
  buy: (productId: string, accountToken: string) => Promise<StoreSale>;
  /** Purchases the store is still waiting for the app to accept. */
  unfinished: () => Promise<StorePurchase[]>;
  /** The active purchases of the store account on this phone. */
  owned: () => Promise<StorePurchase[]>;
  /** Ask the store to look again, which may ask for its password; false when that is closed. */
  sync: () => Promise<boolean>;
  /** Tell the store the app has accepted a purchase, so it stops handing it back. */
  finish: (purchase: StorePurchase) => Promise<void>;
}

/** GAIA's side of a purchase. */
export interface PurchaseServer {
  prepare: (
    cycle: PlanDuration,
    source: CheckoutSource,
  ) => Promise<PreparedApplePurchase>;
  record: (signed: string) => Promise<ApplePurchaseResponse>;
}

export interface PurchaseDeskPorts {
  store: StorePorts;
  server: PurchaseServer;
  /** Whether prepare was refused because the person already pays. */
  alreadyPays: (error: unknown) => boolean;
  /** GAIA has confirmed Pro: read the plan again. */
  onPro: () => void;
  onError: (what: string, error: unknown) => void;
}

/** Where buying stands. */
export type PurchasePhase =
  | { name: "idle" }
  /** The store's sheet is opening or open. */
  | { name: "opening" }
  /** Paid; GAIA is checking it. */
  | { name: "confirming" }
  /** Paid, and GAIA could not be reached to say so. */
  | { name: "unconfirmed" }
  /** Someone else has to approve it. */
  | { name: "waiting" }
  | { name: "done" }
  | { name: "already-pro" }
  /** This phone's store account pays for GAIA on another account. */
  | { name: "other-account"; account: string | null }
  | {
      name: "failed";
      /** Only "unsure" may have been charged. */
      reason: "blocked" | "store" | "server" | "unsure";
    };

export type RestoreOutcome =
  | { name: "restored" }
  | { name: "nothing" }
  | { name: "other-account"; account: string | null }
  | { name: "unreachable" }
  | { name: "no-store" }
  | { name: "closed" };
