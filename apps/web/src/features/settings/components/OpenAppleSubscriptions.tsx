import { LinkButton } from "@/components/shared/LinkButton";
import { APPLE_SUBSCRIPTIONS_URL } from "@/features/settings/utils/appleSubscription";

/** Opens the page where Apple lets a buyer change or cancel. */
export function OpenAppleSubscriptions() {
  return (
    <LinkButton
      variant="accent-soft"
      size="sm"
      href={APPLE_SUBSCRIPTIONS_URL}
      target="_blank"
      rel="noopener noreferrer"
    >
      Open Apple subscriptions
    </LinkButton>
  );
}
