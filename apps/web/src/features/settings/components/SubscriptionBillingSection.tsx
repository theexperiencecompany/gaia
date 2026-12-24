import { Download01Icon } from "@icons";
import { useState } from "react";
import { GaiaButton } from "@/components/shared/GaiaButton";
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

/** How Dodo names a charge the card turned down. */
const FAILED = "failed";

interface SubscriptionBillingSectionProps {
  subscription?: Subscription;
  billingCycle: string;
  nextBillingLabel: string | null;
}

/** Fetch the PDF through the authenticated client and save it (a desktop session's auth never reaches an OS browser). */
async function saveInvoice(paymentId: string) {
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
}: Readonly<SubscriptionBillingSectionProps>) {
  const { data: history } = usePaymentHistory(!!subscription);
  const [downloadingId, setDownloadingId] = useState<string | null>(null);

  const downloadInvoice = async (paymentId: string) => {
    setDownloadingId(paymentId);
    try {
      await saveInvoice(paymentId);
    } catch {
      // The typed client already toasted the failure.
    } finally {
      setDownloadingId(null);
    }
  };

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
            {entry.status === FAILED ? (
              <span className="text-sm text-red-400">Failed</span>
            ) : (
              <GaiaButton
                variant="ghost"
                size="sm"
                isPending={downloadingId === entry.payment_id}
                onPress={() => void downloadInvoice(entry.payment_id)}
              >
                <Download01Icon size={14} />
                Download
              </GaiaButton>
            )}
          </span>
        </SettingsRow>
      ))}
    </SettingsSection>
  );
}
