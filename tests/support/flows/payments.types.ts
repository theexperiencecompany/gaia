import type {
  CreateSubscriptionResponse,
  DodoWebhookAckResponse,
  PlanResponse,
  SubscriptionDocument,
  UserSubscriptionStatus,
} from "@gaia/shared/api/generated";

export type Plan = PlanResponse;

export type CheckoutSession = CreateSubscriptionResponse;

export type SubscriptionStatus = UserSubscriptionStatus;

export interface FreshAccount {
  email: string;
  userId: string;
}

export interface CheckoutSessionRow {
  session_id: string;
  user_id: string;
  product_id: string | null;
  created_at: string;
}

export type SubscriptionRow = Pick<
  SubscriptionDocument,
  "dodo_subscription_id" | "user_id" | "status" | "product_id"
>;

export type WebhookAck = DodoWebhookAckResponse;

export interface WebhookDelivery {
  httpStatus: number;
  ack: WebhookAck;
}
