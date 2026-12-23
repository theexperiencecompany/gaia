import { GUEST_CHECKOUT_KEY } from "../constants";

/** What claims one payment: the browser's checkout session and token, or an emailed link's token alone. */
export interface GuestCheckoutProof {
  sessionId: string | null;
  claimToken: string;
}

const STATUSES = ["open", "paid", "setAside"] as const;

/**
 * Every checkout this browser may have paid for before it had an account.
 * `open`: sent to Dodo, outcome unknown. `paid`: a charge went through, claim
 * it before anything else. `setAside`: nothing to claim yet, or they chose to
 * move on; the proofs stay, but no longer hold up the app.
 */
export interface GuestCheckout {
  /** Newest first. */
  proofs: GuestCheckoutProof[];
  status: (typeof STATUSES)[number];
}

/** One claim round asks about each proof, and the API takes 20 claims a minute. */
const MAX_PROOFS = 3;

function isProof(value: unknown): value is GuestCheckoutProof {
  if (typeof value !== "object" || value === null) return false;
  const candidate = value as Partial<GuestCheckoutProof>;
  return (
    typeof candidate.claimToken === "string" &&
    (candidate.sessionId === null || typeof candidate.sessionId === "string")
  );
}

function isGuestCheckout(value: unknown): value is GuestCheckout {
  if (typeof value !== "object" || value === null) return false;
  const { proofs, status } = value as Partial<GuestCheckout>;
  return (
    Array.isArray(proofs) &&
    proofs.length > 0 &&
    proofs.every(isProof) &&
    STATUSES.some((known) => known === status)
  );
}

export function readGuestCheckout(): GuestCheckout | null {
  if (typeof window === "undefined") return null;
  try {
    const parsed: unknown = JSON.parse(
      localStorage.getItem(GUEST_CHECKOUT_KEY) ?? "null",
    );
    return isGuestCheckout(parsed) ? parsed : null;
  } catch {
    return null;
  }
}

/**
 * Adds a proof beside the ones already held, so a second tab never loses the
 * first one's payment. Throws when storage is unavailable: a payment nobody
 * could claim must not start.
 */
export function addGuestCheckoutProof(
  proof: GuestCheckoutProof,
  status: GuestCheckout["status"],
): void {
  const others = (readGuestCheckout()?.proofs ?? []).filter(
    (held) => held.claimToken !== proof.claimToken,
  );
  const checkout: GuestCheckout = {
    proofs: [proof, ...others].slice(0, MAX_PROOFS),
    status,
  };
  localStorage.setItem(GUEST_CHECKOUT_KEY, JSON.stringify(checkout));
}

export function setGuestCheckoutStatus(status: GuestCheckout["status"]): void {
  const checkout = readGuestCheckout();
  if (!checkout) return;
  localStorage.setItem(
    GUEST_CHECKOUT_KEY,
    JSON.stringify({ ...checkout, status }),
  );
}

export function clearGuestCheckout(): void {
  localStorage.removeItem(GUEST_CHECKOUT_KEY);
}
