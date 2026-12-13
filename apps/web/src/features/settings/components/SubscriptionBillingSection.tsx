import {
  pricingApi,
  type Subscription,
} from "@/features/pricing/api/pricingApi";
import { formatWholeOrCents } from "@/features/pricing/utils/money";
import { ManageBillingButton } from "@/features/settings/components/ManageBillingButton";
import { SettingsRow } from "@/features/settings/components/ui/SettingsRow";
import { SettingsSection } from "@/features/settings/components/ui/SettingsSection";
import { usePaymentHistory } from "@/features/settings/hooks/usePaymentHistory";
import { formatDate } from "@/features/settings/utils/subscriptionSummary";

interface SubscriptionBillingSectionProps {
  subscription?: Subscription;
  billingCycle: string;
  nextBillingLabel: string | null;
}

/** Fetch the PDF through the authenticated client and save it (a desktop session's auth never reaches an OS browser). */
async function downloadInvoice(paymentId: string) {
  const blob = await pricingApi.downloadInvoice(paymentId);
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = `invoice-${paymentId}.pdf`;
  anchor.click();
  URL.revokeObjectURL(url);
}

/** The dated facts about a subscription, its portal action, and its charges. */
export function SubscriptionBillingSection({
  subscription,
  billingCycle,
  nextBillingLabel,
}: SubscriptionBillingSectionProps) {
  const { data: history } = usePaymentHistory(!!subscription);

  return (
    <SettingsSection title="Billing">
      <SettingsRow label="Billing cycle">
        <span className="text-sm capitalize text-zinc-300">{billingCycle}</span>
      </SettingsRow>

      {subscription?.next_billing_date && (
        <SettingsRow
          label="Next billing date"
          description={nextBillingLabel ?? undefined}
        >
          <span className="text-sm text-zinc-300">
            {formatDate(subscription.next_billing_date)}
          </span>
        </SettingsRow>
      )}

      {subscription?.previous_billing_date && (
        <SettingsRow label="Last payment">
          <span className="text-sm text-zinc-300">
            {formatDate(subscription.previous_billing_date)}
          </span>
        </SettingsRow>
      )}

      {subscription?.created_at && (
        <SettingsRow label="Subscribed since">
          <span className="text-sm text-zinc-300">
            {formatDate(subscription.created_at)}
          </span>
        </SettingsRow>
      )}

      {subscription?.cancelled_at && (
        <SettingsRow label="Cancelled on">
          <span className="text-sm text-red-400">
            {formatDate(subscription.cancelled_at)}
          </span>
        </SettingsRow>
      )}

      {subscription?.dodo_subscription_id && (
        <SettingsRow label="Subscription ID" description="For support queries">
          <span
            className="font-mono text-sm text-zinc-500"
            title={subscription.dodo_subscription_id}
          >
            ···{subscription.dodo_subscription_id.slice(-8)}
          </span>
        </SettingsRow>
      )}

      {subscription && (
        <SettingsRow label="Invoices & payment method">
          <ManageBillingButton />
        </SettingsRow>
      )}

      {history?.map((entry) => (
        <SettingsRow
          key={entry.payment_id}
          label={formatDate(entry.created_at)}
          description={entry.payment_method || undefined}
        >
          <span className="flex items-center gap-3">
            <span className="text-sm text-zinc-300">
              {formatWholeOrCents(entry.amount, entry.currency)}
            </span>
            <button
              type="button"
              className="text-sm text-zinc-400 underline underline-offset-4 hover:text-zinc-200"
              onClick={() => {
                void downloadInvoice(entry.payment_id).catch(() => undefined);
              }}
            >
              Invoice
            </button>
          </span>
        </SettingsRow>
      ))}
    </SettingsSection>
  );
}
