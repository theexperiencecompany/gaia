import { GUEST_CHECKOUT_KEY } from "../constants";

/** A checkout started with no account, and the token that claims it after sign-up. */
export interface GuestCheckout {
  sessionId: string;
  claimToken: string;
  /** Dodo sent the visitor back saying the charge went through. */
  returnedPaid: boolean;
}

function isGuestCheckout(value: unknown): value is GuestCheckout {
  if (typeof value !== "object" || value === null) return false;
  const candidate = value as Partial<GuestCheckout>;
  return (
    typeof candidate.sessionId === "string" &&
    typeof candidate.claimToken === "string" &&
    typeof candidate.returnedPaid === "boolean"
  );
}

/** Throws when storage is unavailable: a payment nobody could claim must not start. */
export function writeGuestCheckout(checkout: GuestCheckout): void {
  localStorage.setItem(GUEST_CHECKOUT_KEY, JSON.stringify(checkout));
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

export function markGuestCheckoutPaid(): void {
  const checkout = readGuestCheckout();
  if (checkout) writeGuestCheckout({ ...checkout, returnedPaid: true });
}

export function clearGuestCheckout(): void {
  localStorage.removeItem(GUEST_CHECKOUT_KEY);
}
