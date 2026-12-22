import type {
  ClaimGuestCheckoutRequest,
  CreateCheckoutSessionRequest,
  CreateSubscriptionRequest,
  CreateSubscriptionResponse,
  CustomerPortalLink,
  DiscountCodesResponse,
  GuestCheckoutResponse,
  PaymentHistoryEntry,
  PaymentVerificationResponse,
  PlanResponse,
  SubscriptionDocument,
  UserSubscriptionStatus,
} from "@shared/api/generated";

export type {
  CheckoutSource,
  PaymentVerificationResponse,
  UserSubscriptionStatus,
} from "@shared/api/generated";

import { api } from "@/lib/api/typed";
import type { RequestOrigin } from "@/lib/api/typed.types";

export type Plan = PlanResponse;

/** Where in the product a checkout was started. Mirrors `CheckoutSource` in
 *  `app/models/payment_models.py`; the server emits it as a property on
 *  `payment:checkout_started`, so a new surface adds a member on both sides. */

export type Subscription = SubscriptionDocument;

/**
 * Every call throws the shared `ApiError`, already logged and toasted by the
 * typed client, whose `message` is the backend's own words and whose
 * `envelope.code` is what a caller branches on. Nothing here re-wraps it.
 */
class PricingApi {
  // Get all available plans
  getPlans(activeOnly = true): Promise<Plan[]> {
    return api.get("/api/v1/payments/plans", {
      query: { active_only: activeOnly },
    });
  }

  // The coupon codes the server is configured to advertise
  getDiscountCodes(): Promise<DiscountCodesResponse> {
    return api.get("/api/v1/payments/discount-codes");
  }

  // Create subscription and get payment link
  createSubscription(
    data: CreateSubscriptionRequest,
  ): Promise<CreateSubscriptionResponse> {
    return api.post("/api/v1/payments/subscriptions", { body: data });
  }

  // Mint the Dodo checkout session the embedded overlay opens. The server
  // resolves the Pro plan for the cycle, so no product id crosses the wire.
  createCheckoutSession(
    data: CreateCheckoutSessionRequest,
  ): Promise<CreateSubscriptionResponse> {
    return api.post("/api/v1/payments/checkout-session", { body: data });
  }

  // Mint a checkout for a visitor with no account; they sign up after paying.
  createGuestCheckout(
    data: CreateCheckoutSessionRequest,
  ): Promise<GuestCheckoutResponse> {
    return api.post("/api/v1/payments/guest-checkout", { body: data });
  }

  // Attach a paid guest checkout to the account that is signed in now.
  claimGuestCheckout(
    data: ClaimGuestCheckoutRequest,
  ): Promise<PaymentVerificationResponse> {
    return api.post("/api/v1/payments/guest-checkout/claim", {
      body: data,
      silent: true,
    });
  }

  // Verify payment completion after redirect. `subscriptionId` (from the Dodo
  // return URL) lets the server reconcile against Dodo when the webhook that
  // would have created the row never arrived.
  verifyPayment(
    subscriptionId?: string | null,
  ): Promise<PaymentVerificationResponse> {
    return api.post("/api/v1/payments/verify-payment", {
      body: subscriptionId ? { subscription_id: subscriptionId } : {},
    });
  }

  // Get user subscription status
  getSubscriptionStatus({
    background,
  }: RequestOrigin = {}): Promise<UserSubscriptionStatus> {
    return api.get("/api/v1/payments/subscription-status", { background });
  }

  // Cancel the user's subscription (effective at the end of the billing period)
  cancelSubscription(): Promise<UserSubscriptionStatus> {
    return api.post("/api/v1/payments/subscriptions/cancel", {
      successMessage: "Subscription cancelled",
      errorMessage: "Failed to cancel subscription",
    });
  }

  // Mint a hosted billing portal session (invoices, payment method, cancel, reactivation)
  createCustomerPortal(): Promise<CustomerPortalLink> {
    return api.post("/api/v1/payments/customer-portal", {
      errorMessage: "Failed to open billing portal",
    });
  }

  // This user's charges, newest first
  getPaymentHistory(limit = 50): Promise<PaymentHistoryEntry[]> {
    return api.get("/api/v1/payments/payment-history", {
      query: { limit },
      silent: true,
    });
  }

  // The invoice PDF, fetched through the authenticated client: an OS-browser
  // navigation would lose the desktop app's Electron-session auth (401).
  downloadInvoice(paymentId: string): Promise<Blob> {
    return api.blob("/api/v1/payments/invoices/{payment_id}", {
      path: { payment_id: paymentId },
    });
  }
}

export const pricingApi = new PricingApi();
